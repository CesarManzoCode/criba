#!/usr/bin/env python3
"""C11: the selection does not read data from the future (CONTRACT §12, §16).

Usage: check_no_leak.py <snapshot>

Runs `python3 -m criba normalize` and `select` as subprocesses on the
snapshot and takes the instants `t` of its changes. For the quartiles 1, 2
and 3 of those instants (nearest rank: the `ceil(k * n / 4)`-th smallest
`t`) it writes, in a temporary directory, a copy of the snapshot truncated
at the instant `T`:

- only the attempts (`runs/`) with `run_started_at < T`;
- in each jobs list of those attempts, only the jobs with
  `completed_at < T`, and only the logs of the jobs kept;
- only the `changes/` of changes with `t < T` (in the full model);
- the reference tree as is, and a manifest recomputed with the SHA-256 and
  size of every object kept.

It runs `normalize` and `select` on the truncated copy and compares, for
each change with `t < T`, its selection line with the one of the full
snapshot. A change whose jobs had not finished at `T` is not in the
truncated model, and one whose earliest run had no finished job at `T`
gets a later `t` there: both ask another question and are counted as not
comparable. Every other line must be identical, and the truncated model
cannot have a change that the full one lacks. Exits with 0 only if the
selections are identical at the three instants and at least one change was
compared; with 1 otherwise, printing each difference.

It never imports criba: it runs it as a subprocess from the repository root.
"""

import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def instant(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def before(value, t: datetime) -> bool:
    return isinstance(value, str) and bool(value) and instant(value) < t


def load_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def dumps(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def run(cmd: list[str]) -> str | None:
    proc = subprocess.run([sys.executable, "-m", "criba", *cmd], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return f"criba {cmd[0]} exited with {proc.returncode}: {proc.stderr.strip()}"
    return None


def model_and_selections(snapshot: Path, out: Path) -> tuple[list[dict], list[dict]]:
    """`changes.jsonl` and `selections.jsonl` of `snapshot`, written in `out`."""
    error = run(["normalize", "--snapshot", str(snapshot), "--out", str(out)])
    if error is None:
        error = run(["select", "--normalized", str(out / "normalized"), "--out", str(out / "selections.jsonl")])
    if error is not None:
        raise RuntimeError(error)
    return load_jsonl(out / "normalized" / "changes.jsonl"), load_jsonl(out / "selections.jsonl")


def quartiles(instants: list[datetime]) -> list[datetime]:
    ordered = sorted(instants)
    n = len(ordered)
    return [ordered[max(math.ceil(k * n / 4), 1) - 1] for k in (1, 2, 3)]


def _name(key: str) -> str:
    return key.rsplit("/", 1)[1]


def truncate(snapshot: Path, out: Path, t: datetime, early_changes: set[tuple[str, str]]) -> dict:
    """Write in `out` the copy of `snapshot` truncated at `t`; return the
    number of objects kept by kind."""
    manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    entries = manifest["objects"]

    attempts = set()  # (repo, "<run_id>-<attempt>.json")
    for e in entries:
        if e["kind"] == "run":
            obj = json.loads((snapshot / e["path"]).read_bytes())
            if before(obj.get("run_started_at"), t):
                attempts.add((e["repo"], _name(e["key"])))

    data: dict[str, bytes] = {}
    jobs_kept = set()  # (repo, job_id)
    for e in entries:
        if e["kind"] != "jobs" or (e["repo"], _name(e["key"])) not in attempts:
            continue
        obj = json.loads((snapshot / e["path"]).read_bytes())
        kept = [j for j in obj.get("jobs") or [] if before(j.get("completed_at"), t)]
        obj["jobs"] = kept
        if "total_count" in obj:
            obj["total_count"] = len(kept)
        data[e["key"]] = dumps(obj)
        jobs_kept.update((e["repo"], j["id"]) for j in kept)

    objects, counts = [], {}
    for e in entries:
        kind, name = e["kind"], _name(e["key"])
        if kind == "run":
            keep = (e["repo"], name) in attempts
        elif kind == "jobs":
            keep = e["key"] in data
        elif kind == "log":
            keep = name.endswith(".log.xz") and name[: -len(".log.xz")].isdigit()
            keep = keep and (e["repo"], int(name[: -len(".log.xz")])) in jobs_kept
        elif kind == "changes":
            keep = (e["repo"], name[: -len(".json")]) in early_changes
        else:
            keep = kind == "tree"
        if not keep:
            continue
        body = data.get(e["key"])
        if body is None:
            body = (snapshot / e["path"]).read_bytes()
        target = out / e["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
        objects.append(dict(e, bytes=len(body), sha256=hashlib.sha256(body).hexdigest()))
        counts[kind] = counts.get(kind, 0) + 1
    manifest["objects"] = sorted(objects, key=lambda o: o["key"])
    (out / "manifest.json").write_bytes(dumps(manifest))
    return counts


def differences(full: dict, cut: dict) -> list[str]:
    out = []
    for key in sorted(set(full) | set(cut)):
        a, b = full.get(key), cut.get(key)
        if a == b:
            continue
        if key == "universe" and isinstance(a, list) and isinstance(b, list):
            out.append(f"universe only full {sorted(set(a) - set(b))}, only truncated {sorted(set(b) - set(a))}")
        elif key == "selected" and isinstance(a, list) and isinstance(b, list):
            sa = {s["unit"]: s["reasons"] for s in a}
            sb = {s["unit"]: s["reasons"] for s in b}
            for unit in sorted(set(sa) | set(sb)):
                if sa.get(unit) != sb.get(unit):
                    out.append(f"selected {unit}: full {sa.get(unit)}, truncated {sb.get(unit)}")
        else:
            out.append(f"{key}: full {a!r}, truncated {b!r}")
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_no_leak.py <snapshot>", file=sys.stderr)
        return 2
    snapshot = Path(argv[0]).resolve()
    if not (snapshot / "manifest.json").exists():
        print(f"FAIL: {argv[0]}: no manifest.json")
        return 1

    failures, compared_total = 0, 0
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        try:
            changes, selections = model_and_selections(snapshot, tmp / "full")
        except (RuntimeError, OSError, json.JSONDecodeError) as e:
            print(f"FAIL: full snapshot: {e}")
            return 1
        if not changes:
            print("FAIL: the snapshot has no change")
            return 1
        t_of = {(c["repo"], c["tested_sha"]): instant(c["t"]) for c in changes}
        full_rows = {(s["repo"], s["tested_sha"]): s for s in selections}

        for k, t in enumerate(quartiles(list(t_of.values())), 1):
            stamp = t.strftime("%Y-%m-%dT%H:%M:%SZ")
            early = {key for key, ct in t_of.items() if ct < t}
            cut_dir = tmp / f"cut{k}"
            try:
                counts = truncate(snapshot, cut_dir / "snapshot", t, early)
                _, cut_selections = model_and_selections(cut_dir / "snapshot", cut_dir)
            except (RuntimeError, OSError, KeyError, TypeError, ValueError) as e:
                print(f"FAIL Q{k} {stamp}: truncated snapshot: {e}")
                failures += 1
                continue

            compared = differing = shifted = 0
            seen = set()
            for row in cut_selections:
                key = (row["repo"], row["tested_sha"])
                seen.add(key)
                label = f"Q{k} {stamp} {key[0]} {key[1]}"
                if key not in early or key not in full_rows:
                    failures += 1
                    print(f"FAIL {label}: change of the truncated snapshot without a counterpart before T in the full one")
                    continue
                if instant(row["t"]) != t_of[key]:
                    shifted += 1
                    continue
                compared += 1
                diff = differences(full_rows[key], row)
                if diff:
                    differing += 1
                    print(f"FAIL {label}: " + "; ".join(diff))
            unfinished = len(early - seen)
            failures += differing
            compared_total += compared
            kinds = ", ".join(f"{kind} {n}" for kind, n in sorted(counts.items()))
            print(
                f"Q{k} {stamp}: changes before T {len(early)}, compared {compared}, differing {differing}, "
                f"not comparable {shifted + unfinished} (later t {shifted}, unfinished {unfinished}); kept {kinds}"
            )
            shutil.rmtree(cut_dir, ignore_errors=True)

    if compared_total == 0:
        print("FAIL: no change could be compared")
        return 1
    print(f"failures: {failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
