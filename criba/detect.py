"""Flakiness detector (CONTRACT §9, §10, D7).

Reads `jobs.jsonl`, `results.jsonl` and `snapshot.json` of a normalized
model and keeps the `pass`/`fail` results of usable jobs. They are grouped
by identity `(repo, unit, name, subtest, variant)` and `tested_sha`, and
each group yields evidence:

- `retry_pass`: in one job, a `fail` with `retry_attempt` 1 and a `pass`
  with `retry_attempt` 2. One evidence per job.
- `rerun_pass`: in one run, a `fail` in attempt `n` and a `pass` in an
  attempt `m > n`. One evidence per run; it holds the fails that have a
  later pass and the passes that have an earlier fail.
- `same_commit`: a `fail` and a `pass` in different jobs that are not a
  rerun pair (a later attempt of the same run passing). One evidence per
  group; it holds every fail and pass that belongs to such a pair.

An identity is flaky when it has evidence in at least
`MIN_DISTINCT_COMMITS` different `tested_sha`. Every evidence has at least
one `pass` and one `fail` observation.
"""

import json
from pathlib import Path

from criba.normalize import UNUSABLE
from criba.parse_go import MASS_FAILURE_THRESHOLD

FORMAT = "criba-flaky/1"
MIN_DISTINCT_COMMITS = 1
KINDS = ("retry_pass", "rerun_pass", "same_commit")


class DetectError(Exception):
    pass


def _read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def resolve_normalized(directory: Path | str) -> Path:
    """The folder that holds the model: `directory` itself or its
    `normalized/` child (what `normalize --out` writes)."""
    directory = Path(directory)
    if not (directory / "results.jsonl").exists() and (directory / "normalized" / "results.jsonl").exists():
        return directory / "normalized"
    return directory


def _subtest_key(subtest: str | None) -> tuple:
    return (subtest is not None, subtest or "")


def _identity_order(identity: tuple) -> tuple:
    repo, unit, name, subtest, variant = identity
    return (repo, unit, name, _subtest_key(subtest), variant)


def _observation(r: dict) -> dict:
    return {
        "inferred": r["inferred"],
        "job_id": r["job_id"],
        "log_line": r["log_line"],
        "partition": r["partition"],
        "result": r["result"],
        "retry_attempt": r["retry_attempt"],
        "run_attempt": r["run_attempt"],
        "run_id": r["run_id"],
    }


def _obs_order(o: dict) -> tuple:
    return (o["run_id"], o["run_attempt"], o["job_id"], o["log_line"], o["retry_attempt"], o["result"], o["inferred"])


def _evidence(kind: str, repo: str, tested_sha: str, variant: str, records: list[dict]) -> dict:
    observations = sorted((_observation(r) for r in records), key=_obs_order)
    unique = []
    for o in observations:
        if not unique or unique[-1] != o:
            unique.append(o)
    return {"kind": kind, "observations": unique, "repo": repo, "tested_sha": tested_sha, "variant": variant}


def _is_rerun_pair(fail: dict, passed: dict) -> bool:
    return fail["run_id"] == passed["run_id"] and passed["run_attempt"] > fail["run_attempt"]


def _group_evidence(repo: str, tested_sha: str, variant: str, records: list[dict]) -> list[dict]:
    """Evidence of one identity in one `tested_sha`."""
    fails = [r for r in records if r["result"] == "fail"]
    passes = [r for r in records if r["result"] == "pass"]
    if not fails or not passes:
        return []
    out = []

    jobs = sorted({r["job_id"] for r in records})
    for job_id in jobs:
        f = [r for r in fails if r["job_id"] == job_id and r["retry_attempt"] == 1]
        p = [r for r in passes if r["job_id"] == job_id and r["retry_attempt"] == 2]
        if f and p:
            out.append(_evidence("retry_pass", repo, tested_sha, variant, f + p))

    runs = sorted({r["run_id"] for r in records})
    for run_id in runs:
        rf = [r for r in fails if r["run_id"] == run_id]
        rp = [r for r in passes if r["run_id"] == run_id]
        f = [x for x in rf if any(_is_rerun_pair(x, y) for y in rp)]
        p = [y for y in rp if any(_is_rerun_pair(x, y) for x in rf)]
        if f and p:
            out.append(_evidence("rerun_pass", repo, tested_sha, variant, f + p))

    f, p = [], []
    for x in fails:
        for y in passes:
            if x["job_id"] != y["job_id"] and not _is_rerun_pair(x, y):
                if x not in f:
                    f.append(x)
                if y not in p:
                    p.append(y)
    if f and p:
        out.append(_evidence("same_commit", repo, tested_sha, variant, f + p))
    return out


def _evidence_order(e: dict) -> tuple:
    return (e["tested_sha"], KINDS.index(e["kind"]), [_obs_order(o) for o in e["observations"]])


def detect(normalized_dir: Path | str) -> dict:
    """The `flaky-report.json` object of the model in `normalized_dir`."""
    directory = resolve_normalized(normalized_dir)
    try:
        snapshot = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
        jobs = _read_jsonl(directory / "jobs.jsonl")
        results = _read_jsonl(directory / "results.jsonl")
    except (OSError, json.JSONDecodeError) as e:
        raise DetectError(f"cannot read the normalized model: {e}") from e
    if "manifest_sha256" not in snapshot:
        raise DetectError("snapshot.json has no manifest_sha256")

    usable = {(j["repo"], j["job_id"]) for j in jobs if not UNUSABLE.intersection(j["flags"])}
    groups: dict[tuple, dict[str, list[dict]]] = {}
    counts: dict[tuple, dict[str, int]] = {}
    for r in results:
        if r["result"] not in ("pass", "fail") or (r["repo"], r["job_id"]) not in usable:
            continue
        identity = (r["repo"], r["unit"], r["name"], r["subtest"], r["variant"])
        groups.setdefault(identity, {}).setdefault(r["tested_sha"], []).append(r)
        c = counts.setdefault(identity, {"fail": 0, "pass": 0})
        c[r["result"]] += 1

    flaky = []
    for identity in sorted(groups, key=_identity_order):
        repo, unit, name, subtest, variant = identity
        evidence = []
        for tested_sha in sorted(groups[identity]):
            evidence.extend(_group_evidence(repo, tested_sha, variant, groups[identity][tested_sha]))
        commits = len({e["tested_sha"] for e in evidence})
        if commits < MIN_DISTINCT_COMMITS or not evidence:
            continue
        evidence.sort(key=_evidence_order)
        flaky.append(
            {
                "commits": commits,
                "evidence": evidence,
                "fail_count": counts[identity]["fail"],
                "name": name,
                "pass_count": counts[identity]["pass"],
                "repo": repo,
                "subtest": subtest,
                "unit": unit,
                "variant": variant,
            }
        )
    return {
        "flaky": flaky,
        "format": FORMAT,
        "params": {"mass_failure_threshold": MASS_FAILURE_THRESHOLD, "min_distinct_commits": MIN_DISTINCT_COMMITS},
        "snapshot_sha256": snapshot["manifest_sha256"],
    }
