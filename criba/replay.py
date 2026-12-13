"""Replay of the history and its metrics (CONTRACT §11, §13, D8, D9, D10).

Reads `runs.jsonl`, `jobs.jsonl`, `results.jsonl`, `packages.jsonl`,
`changes.jsonl` and `snapshot.json` of a normalized model, the identities of
a `flaky-report.json` and the rows of a `selections.jsonl`. The selection was
made with the past only (§12); the truth here may use the whole history.

- Replay set: a change enters if the earliest of its runs (by `created_at`,
  then `run_id`) has, in its first attempt with jobs, at least one test
  job, all of them of the change's `tested_sha`, one for each variant the
  change ran in any run or attempt, all usable, and each with its time (Go:
  package lines; ExUnit: `summary.finished_ms`). An attempt without jobs
  ran nothing: a pull request from a fork waits for approval as an
  `action_required` attempt 1 and runs as attempt 2 (§5.1). Otherwise the
  change is excluded and counted under the first motive that applies, in
  this order: `no_first_attempt` (no attempt with jobs), `mixed_commits`,
  `missing_variant`, the first job flag of `EXCLUDE_FLAGS` that one of
  those jobs has, `no_duration`.
- Baseline and saving, in integer milliseconds of that first attempt with
  jobs of the earliest run. Go: baseline = sum of the package durations of
  every job; saving = sum of the durations of the packages whose unit is
  not selected. ExUnit: per variant, `suite_ms` = sum of `finished_ms` of
  its partitions; saving of the variant = `suite_ms * |universe -
  selected| // |universe|` (0 with an empty universe); baseline = sum of
  `suite_ms`.
- Real failure (§11): a top-level identity (Go: `subtest` null; ExUnit:
  every identity) in one variant with at least one `fail` and no `pass`
  (explicit or inferred) in the usable jobs of the change's `tested_sha`,
  over every run and attempt, and not flaky in the report in any variant
  (the identity without its variant is compared). Its key is
  `(repo, tested_sha, variant, unit, name, subtest)`.
- Escape: a real failure whose `unit` is not selected.
- Totals over the replayed changes, and the same per repository in
  `by_repo` (only repositories with a replayed change). `saving_ratio =
  saved_ms / baseline_ms` and `escape_rate = changes_with_escape /
  changes_with_real_failure`, both rounded to 6 decimals and 0.0 when the
  denominator is 0.
"""

import json
from pathlib import Path

from criba import snapshot as snap
from criba.config import RepoConfig, load_config
from criba.detect import resolve_normalized
from criba.download import parse_time
from criba.normalize import UNUSABLE

FORMAT = "criba-replay/1"
FLAKY_FORMAT = "criba-flaky/1"

# Flags that exclude a change (the unusable ones of §7), in the order their
# motive is chosen.
EXCLUDE_FLAGS = ("cancelled", "carried_over", "no_log", "no_test_results", "truncated", "mass_failure")


class ReplayError(Exception):
    pass


def _read_jsonl(path: Path) -> list[dict]:
    return snap.read_jsonl(path)


def _subtest_key(subtest: str | None) -> tuple:
    return (subtest is not None, subtest or "")


def _key_order(key: dict) -> tuple:
    return (key["variant"], key["unit"] or "", key["name"], _subtest_key(key["subtest"]))


def _ratio(num: int, den: int) -> float:
    return round(num / den, 6) if den else 0.0


def totals_of(rows: list[dict]) -> dict:
    """The §13 totals of replayed change rows."""
    baseline = sum(r["baseline_ms"] for r in rows)
    saved = sum(r["saved_ms"] for r in rows)
    with_real = sum(1 for r in rows if r["real_failures"])
    with_escape = sum(1 for r in rows if r["escaped"])
    return {
        "baseline_ms": baseline,
        "changes": len(rows),
        "changes_with_escape": with_escape,
        "changes_with_real_failure": with_real,
        "escape_rate": _ratio(with_escape, with_real),
        "escaped_failures": sum(len(r["escaped"]) for r in rows),
        "real_failures": sum(len(r["real_failures"]) for r in rows),
        "saved_ms": saved,
        "saving_ratio": _ratio(saved, baseline),
    }


def first_run(change: dict, created: dict[tuple, object]) -> int | None:
    """`run_id` of the earliest run of `change` (by `created_at`, then id)."""
    dated = [(created[(change["repo"], r)], r) for r in change["run_ids"] if (change["repo"], r) in created]
    return min(dated)[1] if dated else None


def exclusion(change: dict, attempt1: list[dict], variants: set[str], language: str, packages: dict) -> str | None:
    """The motive that excludes `change`, or None if it is replayed."""
    if not attempt1:
        return "no_first_attempt"
    if any(j["tested_sha"] != change["tested_sha"] for j in attempt1):
        return "mixed_commits"
    if not variants <= {j["variant"] for j in attempt1}:
        return "missing_variant"
    flags = set()
    for j in attempt1:
        flags.update(j["flags"])
    for flag in EXCLUDE_FLAGS:
        if flag in flags:
            return flag
    for j in attempt1:
        if language == "go":
            if not packages.get((j["repo"], j["job_id"])):
                return "no_duration"
        elif not j.get("summary") or not isinstance(j["summary"].get("finished_ms"), int):
            return "no_duration"
    return None


def saving(attempt1: list[dict], language: str, packages: dict, universe: set, selected: set) -> tuple[int, int]:
    """`(baseline_ms, saved_ms)` of the first attempt with jobs of the
    earliest run (§13)."""
    if language == "go":
        baseline = saved = 0
        for j in attempt1:
            for p in packages[(j["repo"], j["job_id"])]:
                baseline += p["duration_ms"]
                if p["unit"] not in selected:
                    saved += p["duration_ms"]
        return baseline, saved
    suites: dict[str, int] = {}
    for j in attempt1:
        suites[j["variant"]] = suites.get(j["variant"], 0) + j["summary"]["finished_ms"]
    skipped = len(universe - selected)
    baseline = saved = 0
    for variant in sorted(suites):
        baseline += suites[variant]
        if universe:
            saved += suites[variant] * skipped // len(universe)
    return baseline, saved


def real_failures(change: dict, language: str, results: list[dict], flaky: set) -> list[dict]:
    """§11 keys of the real failures of `change`, sorted. `results` are the
    results of the usable jobs of its `tested_sha`; `flaky` holds the
    `(repo, unit, name, subtest)` flaky in some variant."""
    fails, passes = set(), set()
    for r in results:
        if language == "go" and r["subtest"] is not None:
            continue
        identity = (r["variant"], r["unit"], r["name"], r["subtest"])
        if r["result"] == "fail":
            fails.add(identity)
        elif r["result"] == "pass":
            passes.add(identity)
    keys = []
    for variant, unit, name, subtest in fails - passes:
        if (change["repo"], unit, name, subtest) in flaky:
            continue
        keys.append(
            {
                "name": name,
                "repo": change["repo"],
                "subtest": subtest,
                "tested_sha": change["tested_sha"],
                "unit": unit,
                "variant": variant,
            }
        )
    return sorted(keys, key=_key_order)


def replay(
    normalized_dir: Path | str,
    flaky_report: dict,
    selections: list[dict],
    config: dict[str, RepoConfig] | None = None,
) -> dict:
    """The `replay-report.json` object of the model in `normalized_dir`."""
    config = load_config() if config is None else config
    directory = resolve_normalized(normalized_dir)
    try:
        snapshot = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
        runs = _read_jsonl(directory / "runs.jsonl")
        jobs = _read_jsonl(directory / "jobs.jsonl")
        results = _read_jsonl(directory / "results.jsonl")
        package_rows = _read_jsonl(directory / "packages.jsonl")
        changes = _read_jsonl(directory / "changes.jsonl")
    except (OSError, json.JSONDecodeError) as e:
        raise ReplayError(f"cannot read the normalized model: {e}") from e
    if flaky_report.get("format") != FLAKY_FORMAT:
        raise ReplayError(f"the flaky report is not {FLAKY_FORMAT}")
    if flaky_report.get("snapshot_sha256") != snapshot.get("manifest_sha256"):
        raise ReplayError("the flaky report belongs to another snapshot")
    flaky = {(f["repo"], f["unit"], f["name"], f["subtest"]) for f in flaky_report["flaky"]}

    chosen: dict[tuple, dict] = {}
    for row in selections:
        key = (row["repo"], row["tested_sha"])
        if key in chosen:
            raise ReplayError(f"{key[0]} {key[1]}: repeated selection")
        chosen[key] = row

    created: dict[tuple, object] = {}
    for run in runs:
        if run.get("created_at"):
            stamp = parse_time(run["created_at"])
            key = (run["repo"], run["run_id"])
            if key not in created or stamp < created[key]:
                created[key] = stamp

    packages: dict[tuple, list[dict]] = {}
    for p in package_rows:
        packages.setdefault((p["repo"], p["job_id"]), []).append(p)

    attempts: dict[tuple, list[dict]] = {}
    first_attempt: dict[tuple, int] = {}  # (repo, run_id) -> first attempt with jobs
    commit_jobs: dict[tuple, list[dict]] = {}
    for j in jobs:
        attempts.setdefault((j["repo"], j["run_id"], j["run_attempt"]), []).append(j)
        run = (j["repo"], j["run_id"])
        first_attempt[run] = min(first_attempt.get(run, j["run_attempt"]), j["run_attempt"])
        commit_jobs.setdefault((j["repo"], j["tested_sha"]), []).append(j)
    usable_ids = {(j["repo"], j["job_id"]) for j in jobs if not UNUSABLE.intersection(j["flags"])}
    commit_results: dict[tuple, list[dict]] = {}
    for r in results:
        if (r["repo"], r["job_id"]) in usable_ids:
            commit_results.setdefault((r["repo"], r["tested_sha"]), []).append(r)

    rows, excluded = [], {}
    ordered = sorted(changes, key=lambda c: (parse_time(c["t"]), c["repo"], c["tested_sha"]))
    for change in ordered:
        repo, sha = change["repo"], change["tested_sha"]
        if repo not in config:
            raise ReplayError(f"{repo}: not in criba.toml")
        sel = chosen.pop((repo, sha), None)
        if sel is None:
            raise ReplayError(f"{repo} {sha}: no selection")
        if sel["t"] != change["t"]:
            raise ReplayError(f"{repo} {sha}: the selection has t {sel['t']}, the change {change['t']}")
        language = config[repo].language

        run_ids = set(change["run_ids"])
        variants = {
            j["variant"]
            for j in commit_jobs.get((repo, sha), [])
            if j["run_id"] in run_ids and "carried_over" not in j["flags"]
        }
        run_id = first_run(change, created)
        attempt1 = attempts.get((repo, run_id, first_attempt.get((repo, run_id))), [])
        motive = exclusion(change, attempt1, variants, language, packages)
        if motive is not None:
            excluded[motive] = excluded.get(motive, 0) + 1
            continue

        universe = set(sel["universe"])
        selected = {s["unit"] for s in sel["selected"]}
        baseline_ms, saved_ms = saving(attempt1, language, packages, universe, selected)
        real = real_failures(change, language, commit_results.get((repo, sha), []), flaky)
        rows.append(
            {
                "baseline_ms": baseline_ms,
                "escaped": [k for k in real if k["unit"] not in selected],
                "real_failures": real,
                "repo": repo,
                "saved_ms": saved_ms,
                "selected": len(selected),
                "t": change["t"],
                "tested_sha": sha,
                "universe": len(universe),
            }
        )
    if chosen:
        repo, sha = sorted(chosen)[0]
        raise ReplayError(f"{repo} {sha}: selection of an unknown change")

    by_repo = {}
    for repo in sorted({r["repo"] for r in rows}):
        by_repo[repo] = totals_of([r for r in rows if r["repo"] == repo])
    return {
        "by_repo": by_repo,
        "changes": rows,
        "excluded": excluded,
        "format": FORMAT,
        "snapshot_sha256": snapshot["manifest_sha256"],
        "totals": totals_of(rows),
    }
