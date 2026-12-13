"""Test selection with reasons (CONTRACT §12, D6, D17).

For each change of `changes.jsonl`, in order of `t`, the selection uses
only its changed files, the reference index of `tree.json` and the jobs
with `completed_at < t`:

1. Universe: test units of the index (Go: directories of files matching
   `test_glob`; ExUnit: the files matching it) ∪ units seen in results of
   jobs with `completed_at < t` (whatever their flags; `?` and null are not
   units) ∪ units of the test files the change adds or modifies (every
   status but `removed`). A pass inferred between ExUnit jobs (`inferred`
   with `retry_attempt` 1) gives no unit: normalization copies its unit
   from a failing job of the same commit, which may finish after `t`; when
   that job finished before `t`, its own result already gives the unit.
2. `run_all:<glob>` / `run_all:files_truncated`: every unit of the universe.
3. Go: each changed `.go` file in directory `d` selects `d` if it is a unit
   (`changed_package`); a changed non-test `.go` file also selects every
   unit that imports `d` transitively by `go_imports` (`imports:<d>`).
4. ExUnit: a changed test file selects itself (`changed_test_file`); a
   changed `lib/x/y.ex` selects `test/x/y_test.exs` if it is a unit
   (`mirror:<file>`) and each test file whose `ex_refs` holds a module the
   file defines in `ex_defs` (`references:<Module>`).
5. `cofailure:<file>`: each unit with an identity that failed without a
   pass in the same `tested_sha` and variant, counting only usable jobs
   with `completed_at < t`, in an earlier change (`t' < t`) that shares the
   changed file with this one. A pass inferred between ExUnit jobs counts
   only if a job of its commit, variant and partition that finished before
   `t` fails the identity, so a later failing job cannot add it.
6. Base of a pull request: the base is the earlier change (`t' < t`) whose
   `tested_sha` is the change's `base_sha`. It is verified at `t` when, for
   every `(variant, partition)` of the repository's jobs finished before
   `t`, a usable job of its commit with that pair finished before `t`.
   While it is not verified, its files count as changed files of this
   change: rules 1-5 apply to them with the reason prefixed by `base:`
   (co-failure skips the base itself). Every unit with a failure of the
   base commit, counted as in rule 5, is selected (`base_failure:<sha>`).

Renamed files are read under both `filename` and `previous_filename` for
`run_all` and the structural rules; co-failure compares `filename` only.

`select_change` decides one change: it receives `t` and a `Past` whose
jobs and changes are all before `t` (it refuses anything else), so it
cannot see the future.
"""

import bisect
import json
import posixpath
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from criba import snapshot as snap
from criba.config import RepoConfig, load_config
from criba.detect import resolve_normalized
from criba.download import parse_time
from criba.normalize import UNUSABLE

NOT_UNITS = frozenset({None, "?"})


class SelectError(Exception):
    pass


@dataclass(frozen=True)
class PastJob:
    """What a finished job tells the selection."""

    completed_at: datetime
    units: frozenset
    # `(tested_sha, variant, unit, name, subtest)` with a `fail` / a `pass`
    # read in the job's own log; empty for unusable jobs.
    fails: frozenset
    passes: frozenset
    # Same keys with a pass inferred from another job of the same commit,
    # variant and partition (§8.2); it counts only while a job of that trio
    # that finished before `t` fails the identity.
    inferred: frozenset = frozenset()
    partition: int | None = None
    tested_sha: str | None = None
    variant: str | None = None
    usable: bool = False


@dataclass(frozen=True)
class Past:
    """Everything of one repository known before an instant."""

    jobs: tuple  # of PastJob
    changes: tuple  # of change dicts


def glob_regex(pattern: str) -> re.Pattern:
    """`**/` = zero or more directories, `**` = anything, `*` = anything
    but `/`, `?` = one character but `/`. Matches the whole path."""
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.DOTALL)


def go_dir(path: str) -> str:
    return posixpath.dirname(path) or "."


def mirror_of(lib_file: str) -> str:
    """`lib/x/y.ex` -> `test/x/y_test.exs`."""
    return "test/" + lib_file[len("lib/") : -len(".ex")] + "_test.exs"


def _is_lib_ex(path: str) -> bool:
    return path.startswith("lib/") and path.endswith(".ex")


def _paths(entry: dict) -> list[str]:
    paths = [entry["filename"]]
    if entry.get("previous_filename") and entry["previous_filename"] != entry["filename"]:
        paths.append(entry["previous_filename"])
    return paths


def _test_unit(cfg: RepoConfig, path: str) -> str:
    return go_dir(path) if cfg.language == "go" else path


def _dependents(tree: dict, directory: str) -> set[str]:
    """Directories that import `directory` transitively (itself excluded)."""
    reverse: dict[str, set[str]] = {}
    for d, imports in (tree.get("go_imports") or {}).items():
        for imported in imports:
            reverse.setdefault(imported, set()).add(d)
    seen, stack = set(), [directory]
    while stack:
        for d in reverse.get(stack.pop(), ()):
            if d not in seen:
                seen.add(d)
                stack.append(d)
    seen.discard(directory)
    return seen


def base_of(change: dict, past: Past) -> dict | None:
    """The earlier change whose `tested_sha` is the base of `change`."""
    if not change.get("base_sha"):
        return None
    return next((c for c in past.changes if c["tested_sha"] == change["base_sha"]), None)


def verified(tested_sha: str, past: Past) -> bool:
    """A usable job of `tested_sha` finished for every `(variant,
    partition)` of the jobs finished before `t`."""
    mine = {(j.variant, j.partition) for j in past.jobs if j.usable and j.tested_sha == tested_sha}
    return bool(mine) and {(j.variant, j.partition) for j in past.jobs} <= mine


def select_change(change: dict, t: datetime, cfg: RepoConfig, tree: dict | None, past: Past) -> dict:
    """The selection of `change` at instant `t` from data before `t` only."""
    for job in past.jobs:
        if job.completed_at >= t:
            raise SelectError(f"{change['tested_sha']}: a job completed at or after t was given")
    for other in past.changes:
        if parse_time(other["t"]) >= t:
            raise SelectError(f"{change['tested_sha']}: a change at or after t was given")
    tree = tree or {}
    test_glob = glob_regex(cfg.test_glob)
    # Each source of changed files with the prefix of its reasons.
    sources = [("", change)]
    base = base_of(change, past)
    if base is not None and not verified(base["tested_sha"], past):
        sources.append(("base:", base))

    universe = {_test_unit(cfg, f) for f in tree.get("files") or [] if test_glob.match(f)}
    for job in past.jobs:
        universe |= job.units
    for _prefix, source in sources:
        for entry in source["files"]:
            if entry.get("status") != "removed" and test_glob.match(entry["filename"]):
                universe.add(_test_unit(cfg, entry["filename"]))
    universe -= NOT_UNITS

    reasons: dict[str, set[str]] = {}

    def add(unit: str, reason: str) -> None:
        if unit in universe:
            reasons.setdefault(unit, set()).add(reason)

    run_all = set()
    globs = [(g, glob_regex(g)) for g in cfg.run_all]
    for prefix, source in sources:
        if source["files_truncated"]:
            run_all.add(f"{prefix}run_all:files_truncated")
        for entry in source["files"]:
            for path in _paths(entry):
                run_all.update(f"{prefix}run_all:{g}" for g, rx in globs if rx.match(path))
    if run_all:
        for unit in universe:
            for reason in run_all:
                add(unit, reason)

    if cfg.language == "go":
        for prefix, source in sources:
            for entry in source["files"]:
                for path in _paths(entry):
                    if not path.endswith(".go"):
                        continue
                    d = go_dir(path)
                    add(d, f"{prefix}changed_package")
                    if not test_glob.match(path):
                        for unit in _dependents(tree, d):
                            add(unit, f"{prefix}imports:{d}")
    else:
        by_module: dict[str, set[str]] = {}
        for test_file, modules in (tree.get("ex_refs") or {}).items():
            for module in modules:
                by_module.setdefault(module, set()).add(test_file)
        ex_defs = tree.get("ex_defs") or {}
        for prefix, source in sources:
            for entry in source["files"]:
                for path in _paths(entry):
                    if test_glob.match(path):
                        add(path, f"{prefix}changed_test_file")
                    elif _is_lib_ex(path):
                        add(mirror_of(path), f"{prefix}mirror:{path}")
                        for module in ex_defs.get(path) or []:
                            for test_file in by_module.get(module, ()):
                                add(test_file, f"{prefix}references:{module}")

    fails, passes = set(), set()
    for job in past.jobs:
        fails |= job.fails
        passes |= job.passes
    trio_fails = {(job.partition, key) for job in past.jobs for key in job.fails}
    for job in past.jobs:
        passes.update(key for key in job.inferred if (job.partition, key) in trio_fails)
    failed_units: dict[str, set[str]] = {}
    for key in fails - passes:
        tested_sha, _variant, unit, _name, _subtest = key
        if unit not in NOT_UNITS:
            failed_units.setdefault(tested_sha, set()).add(unit)
    for prefix, source in sources:
        mine = {entry["filename"] for entry in source["files"]}
        for other in past.changes:
            if other["tested_sha"] in (change["tested_sha"], source["tested_sha"]):
                continue
            units = failed_units.get(other["tested_sha"])
            if not units:
                continue
            for shared in mine.intersection(e["filename"] for e in other["files"]):
                for unit in units:
                    add(unit, f"{prefix}cofailure:{shared}")
    if change.get("base_sha"):
        for unit in failed_units.get(change["base_sha"], ()):
            add(unit, f"base_failure:{change['base_sha']}")

    return {
        "repo": change["repo"],
        "run_all": bool(run_all),
        "selected": [{"reasons": sorted(reasons[u]), "unit": u} for u in sorted(reasons)],
        "t": change["t"],
        "tested_sha": change["tested_sha"],
        "universe": sorted(universe),
    }


def _read_jsonl(path: Path) -> list[dict]:
    return snap.read_jsonl(path)


def _inferred_between_jobs(r: dict) -> bool:
    return bool(r.get("inferred")) and r.get("retry_attempt") == 1


def _past_jobs(jobs: list[dict], results: list[dict]) -> dict[str, list[PastJob]]:
    """Finished jobs of each repository, sorted by `completed_at`."""
    by_job: dict[tuple, list[dict]] = {}
    for r in results:
        by_job.setdefault((r["repo"], r["job_id"]), []).append(r)
    out: dict[str, list[PastJob]] = {}
    for j in jobs:
        if not j.get("completed_at"):
            continue
        rows = by_job.get((j["repo"], j["job_id"]), [])
        usable = not UNUSABLE.intersection(j["flags"])
        fails, passes, inferred = set(), set(), set()
        if usable:
            for r in rows:
                key = (r["tested_sha"], r["variant"], r["unit"], r["name"], r["subtest"])
                if r["result"] == "fail":
                    fails.add(key)
                elif r["result"] == "pass":
                    (inferred if _inferred_between_jobs(r) else passes).add(key)
        out.setdefault(j["repo"], []).append(
            PastJob(
                completed_at=parse_time(j["completed_at"]),
                units=frozenset(r["unit"] for r in rows if not _inferred_between_jobs(r)) - NOT_UNITS,
                fails=frozenset(fails),
                passes=frozenset(passes),
                inferred=frozenset(inferred),
                partition=j.get("partition"),
                tested_sha=j["tested_sha"],
                variant=j["variant"],
                usable=usable,
            )
        )
    for repo_jobs in out.values():
        repo_jobs.sort(key=lambda p: p.completed_at)
    return out


def select(normalized_dir: Path | str, config: dict[str, RepoConfig] | None = None) -> list[dict]:
    """The `selections.jsonl` rows of the model in `normalized_dir`."""
    config = load_config() if config is None else config
    directory = resolve_normalized(normalized_dir)
    try:
        changes = _read_jsonl(directory / "changes.jsonl")
        jobs = _read_jsonl(directory / "jobs.jsonl")
        results = _read_jsonl(directory / "results.jsonl")
        trees = json.loads((directory / "tree.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise SelectError(f"cannot read the normalized model: {e}") from e

    past_jobs = _past_jobs(jobs, results)
    stamps = {repo: [p.completed_at for p in pj] for repo, pj in past_jobs.items()}
    timed = sorted((((parse_time(c["t"]), c["repo"], c["tested_sha"]), c) for c in changes), key=lambda x: x[0])

    rows = []
    for (t, repo, _sha), change in timed:
        if repo not in config:
            raise SelectError(f"{repo}: not in criba.toml")
        k = bisect.bisect_left(stamps.get(repo, []), t)
        past = Past(
            jobs=tuple(past_jobs.get(repo, [])[:k]),
            changes=tuple(c for (ct, crepo, _), c in timed if crepo == repo and ct < t),
        )
        rows.append(select_change(change, t, config[repo], trees.get(repo), past))
    return rows
