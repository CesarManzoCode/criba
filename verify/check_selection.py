#!/usr/bin/env python3
"""C9: every selection follows the rules of CONTRACT §12 (§16).

Usage: check_selection.py <normalized> <selections>

`<normalized>` is the `normalized/` folder or the folder that contains it;
`<selections>` is a `selections.jsonl`. The repository settings come from
`criba.toml` at the root of this repository. For each change of
`changes.jsonl` it checks its selection line:

- there is exactly one, with the change's `t`, and no line names a change
  that does not exist;
- the selection is a subset of the universe, without repeated units, and
  every selected unit has at least one reason;
- the universe holds only units of the reference index (Go: directory of a
  file matching `test_glob`; ExUnit: the file), units of results of jobs
  with `completed_at < t`, or units of the change's own test files;
- the change's own units are selected: Go, the directory of each changed
  `.go` file if it is in the universe (always, for an added or modified
  test file); ExUnit, each added or modified test file, a removed one if it
  is in the universe, and the mirror `test/x/y_test.exs` of each changed
  `lib/x/y.ex` if it is in the universe;
- `run_all` is true when a changed file matches a `run_all` glob or
  `files_truncated` is true, and `run_all` implies selecting the whole
  universe;
- base of a pull request: the earlier change (`t' < t`) whose `tested_sha`
  is the `base_sha`. While it is not verified at `t` (a usable job of its
  commit finished before `t` for every `(variant, partition)` of the
  repository's jobs finished before `t`), its files count as changed files
  for the three checks above. Every unit with an identity that failed
  without a pass in the base commit and the same variant, in usable jobs
  finished before `t`, is selected; a pass inferred between ExUnit jobs
  counts only if a job of the same partition finished before `t` fails the
  identity.

It prints each failing change with its problems and exits with 0 only if
there is none, with 1 otherwise or when an input cannot be read.

It never imports criba: paths, globs and times are handled here.
"""

import fnmatch
import json
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / "criba.toml"
UNUSABLE = {"carried_over", "cancelled", "no_log", "no_test_results", "truncated", "mass_failure"}


def model_dir(path: Path) -> Path:
    if (path / "changes.jsonl").exists():
        return path
    return path / "normalized"


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def instant(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def segments_match(pattern: list[str], path: list[str]) -> bool:
    if not pattern:
        return not path
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        return any(segments_match(rest, path[i:]) for i in range(len(path) + 1))
    return bool(path) and fnmatch.fnmatchcase(path[0], head) and segments_match(rest, path[1:])


def glob_match(pattern: str, path: str) -> bool:
    """Whole-path glob: `**` is any number of directories, `*` and `?` stay
    inside one path segment."""
    return segments_match(pattern.split("/"), path.split("/"))


def parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else "."


def unit_of(language: str, path: str) -> str:
    return parent(path) if language == "go" else path


def problems_of(
    change: dict, sel: dict, repo_cfg: dict, tree: dict, results_before: set, base: dict | None = None, base_failed: set = frozenset()
) -> list[str]:
    language = repo_cfg["language"]
    test_glob = repo_cfg["test_glob"]
    problems = []
    if sel["t"] != change["t"]:
        problems.append(f"t is {sel['t']}, the change has {change['t']}")

    universe = sel["universe"]
    universe_set = set(universe)
    if len(universe_set) != len(universe):
        problems.append("repeated units in the universe")
    selected_units = [s["unit"] for s in sel["selected"]]
    selected = set(selected_units)
    if len(selected) != len(selected_units):
        problems.append("repeated units in the selection")
    outside = sorted(selected - universe_set)
    if outside:
        problems.append(f"selected outside the universe: {outside}")
    for s in sel["selected"]:
        if not s.get("reasons"):
            problems.append(f"no reason for {s['unit']}")

    allowed = {unit_of(language, f) for f in tree.get("files") or [] if glob_match(test_glob, f)}
    allowed |= results_before
    files = list(change["files"])
    truncated = bool(change["files_truncated"])
    if base is not None:
        files += base["files"]
        truncated = truncated or bool(base["files_truncated"])
    for entry in files:
        if glob_match(test_glob, entry["filename"]):
            allowed.add(unit_of(language, entry["filename"]))
    foreign = sorted(universe_set - allowed)
    if foreign:
        problems.append(f"universe units without a source: {foreign}")

    must = set()
    for entry in files:
        name = entry["filename"]
        kept = entry.get("status") != "removed"
        is_test = glob_match(test_glob, name)
        if language == "go" and name.endswith(".go"):
            d = parent(name)
            if (is_test and kept) or d in universe_set:
                must.add(d)
        elif language == "exunit":
            if is_test and (kept or name in universe_set):
                must.add(name)
            elif name.startswith("lib/") and name.endswith(".ex"):
                mirror = "test/" + name[len("lib/") : -len(".ex")] + "_test.exs"
                if mirror in universe_set:
                    must.add(mirror)
    missing = sorted(must - selected)
    if missing:
        problems.append(f"own units not selected: {missing}")
    missing = sorted(base_failed - selected)
    if missing:
        problems.append(f"failing units of the base not selected: {missing}")

    expect_all = truncated or any(
        glob_match(g, entry["filename"]) for g in repo_cfg["run_all"] for entry in files
    )
    if expect_all and not sel["run_all"]:
        problems.append("run_all expected (run_all glob or files_truncated) but false")
    if sel["run_all"] and selected != universe_set:
        problems.append(f"run_all without the whole universe: {len(selected)} of {len(universe_set)}")
    return problems


def base_verified(tested_sha: str, done_before: list[dict], usable: set) -> bool:
    """A usable job of `tested_sha` finished before `t` for every `(variant,
    partition)` of the jobs finished before `t`."""
    mine = {
        (j["variant"], j["partition"])
        for j in done_before
        if j["tested_sha"] == tested_sha and (j["repo"], j["job_id"]) in usable
    }
    return bool(mine) and {(j["variant"], j["partition"]) for j in done_before} <= mine


def base_failures(rows: list[tuple], finished: dict, t: datetime) -> set:
    """Units with an identity that fails without a pass in the base commit,
    from usable jobs finished before `t`."""
    rows = [row for row in rows if row[0] in finished and finished[row[0]] < t]
    failing = {(partition, ident) for _job, partition, ident, result, _between in rows if result == "fail"}
    fails, passes = set(), set()
    for _job, partition, ident, result, between in rows:
        if result == "fail":
            fails.add(ident)
        elif not between or (partition, ident) in failing:
            passes.add(ident)
    return {ident[1] for ident in fails - passes} - {None, "?"}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_selection.py <normalized> <selections>", file=sys.stderr)
        return 2
    try:
        directory = model_dir(Path(argv[0]))
        changes = load_jsonl(directory / "changes.jsonl")
        jobs = load_jsonl(directory / "jobs.jsonl")
        trees = json.loads((directory / "tree.json").read_text(encoding="utf-8"))
        selections = load_jsonl(Path(argv[1]))
        with open(CONFIG, "rb") as f:
            config = tomllib.load(f)
    except (OSError, json.JSONDecodeError, tomllib.TOMLDecodeError) as e:
        print(f"FAIL: cannot read the inputs: {e}")
        return 1

    finished = {}
    for j in jobs:
        if j.get("completed_at"):
            finished[(j["repo"], j["job_id"])] = instant(j["completed_at"])
    by_id = {(j["repo"], j["job_id"]): j for j in jobs}
    usable = {key for key, j in by_id.items() if not UNUSABLE & set(j["flags"])}
    base_shas = {(c["repo"], c["base_sha"]) for c in changes if c.get("base_sha")}
    # Streamed: only the units of each job and the outcomes of base commits
    # are kept, the whole results.jsonl does not fit in the 1 GiB of
    # CONTRACT §1 as dicts.
    units_by_job: dict[tuple, set] = {}
    base_rows: dict[tuple, list[tuple]] = {}
    try:
        with open(directory / "results.jsonl", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    job_key = (r["repo"], r["job_id"])
                    units_by_job.setdefault(job_key, set()).add(r["unit"])
                    if (r["repo"], r["tested_sha"]) in base_shas and job_key in usable and r["result"] in ("fail", "pass"):
                        between = bool(r["inferred"]) and r["retry_attempt"] == 1
                        ident = (r["variant"], r["unit"], r["name"], r["subtest"])
                        base_rows.setdefault((r["repo"], r["tested_sha"]), []).append(
                            (job_key, r["partition"], ident, r["result"], between)
                        )
    except (OSError, json.JSONDecodeError) as e:
        print(f"FAIL: cannot read the inputs: {e}")
        return 1
    by_sha = {(c["repo"], c["tested_sha"]): c for c in changes}

    by_change: dict[tuple, list[dict]] = {}
    for sel in selections:
        by_change.setdefault((sel.get("repo"), sel.get("tested_sha")), []).append(sel)

    failing = 0
    known = set()
    for change in changes:
        key = (change["repo"], change["tested_sha"])
        known.add(key)
        label = f"{change['repo']} {change['tested_sha']}"
        found = by_change.get(key, [])
        if len(found) != 1:
            failing += 1
            print(f"FAIL {label}: {len(found)} selection lines")
            continue
        repo_cfg = config.get(change["repo"])
        if repo_cfg is None:
            failing += 1
            print(f"FAIL {label}: repository not in criba.toml")
            continue
        t = instant(change["t"])
        before = set()
        done_before = []
        for job_key, done in finished.items():
            if job_key[0] == change["repo"] and done < t:
                before |= units_by_job.get(job_key, set())
                done_before.append(by_id[job_key])
        base = by_sha.get((change["repo"], change.get("base_sha")))
        if base is not None and (instant(base["t"]) >= t or base_verified(base["tested_sha"], done_before, usable)):
            base = None
        failed = base_failures(base_rows.get((change["repo"], change.get("base_sha")), []), finished, t)
        try:
            problems = problems_of(change, found[0], repo_cfg, trees.get(change["repo"]) or {}, before, base, failed)
        except (KeyError, TypeError, AttributeError) as e:
            problems = [f"malformed selection: {e!r}"]
        if problems:
            failing += 1
            print(f"FAIL {label}: " + "; ".join(problems))
    for key in sorted(set(by_change) - known, key=str):
        failing += 1
        print(f"FAIL {key[0]} {key[1]}: selection of an unknown change")

    print(f"failing_changes: {failing}")
    return 0 if failing == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
