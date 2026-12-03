#!/usr/bin/env python3
"""C12: recompute the cost of flakiness and compare it exactly (CONTRACT §14, §16).

Usage: recompute_cost.py <normalized> <flaky-report> <cost-report>

`<normalized>` is the `normalized/` folder or the folder that contains it.
From `jobs.jsonl`, `results.jsonl` and the flaky identities of the report
it recomputes, on its own:

- internal retries: every job not carried over with `retry_ms`; cost
  `retry_ms`, split among the identities failing with `retry_attempt` 1 in
  that job;
- reruns: every attempt `m > 1` of a run whose attempt `m - 1` has a
  `fail`; cost = sum of `duration_ms` (null as 0) of the jobs of attempt
  `m` not carried over, split among the identities failing in attempt
  `m - 1`;
- exact split: `C // k` each and 1 ms more for the first `C % k` in
  identity order `(repo, unit, name, subtest with null first, variant)`.

Then it compares `format`, `snapshot_sha256`, every `per_test` entry (one
per flaky identity, in identity order) and `totals`. Exits with 0 only if
all match exactly, with 1 listing the differences or when a file cannot be
read.

It never imports criba.
"""

import json
import sys
from pathlib import Path


def model_dir(path: Path) -> Path:
    if (path / "results.jsonl").exists():
        return path
    return path / "normalized"


def iter_jsonl(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def load_jsonl(path: Path) -> list[dict]:
    return list(iter_jsonl(path))


def ident(row: dict) -> tuple:
    return (row["repo"], row["unit"], row["name"], row["subtest"], row["variant"])


def sort_key(identity: tuple) -> tuple:
    repo, unit, name, subtest, variant = identity
    if subtest is None:
        return (repo, unit, name, 0, "", variant)
    return (repo, unit, name, 1, subtest, variant)


def shares(total: int, people: list[tuple]) -> dict[tuple, int]:
    ordered = sorted(people, key=sort_key)
    k = len(ordered)
    out = {}
    for i, who in enumerate(ordered):
        out[who] = total // k + (1 if i < total % k else 0)
    return out


def recompute(jobs: list[dict], results: list[dict], flaky: set, snapshot_sha: str) -> dict:
    fails_by_job: dict[tuple, set] = {}
    first_try_fails: dict[tuple, set] = {}
    for r in results:
        if r["result"] == "fail":
            where = (r["repo"], r["run_id"], r["run_attempt"], r["job_id"])
            fails_by_job.setdefault(where, set()).add(ident(r))
            if r["retry_attempt"] == 1:
                first_try_fails.setdefault(where, set()).add(ident(r))

    charges = []  # (counter, cost, identities)
    for j in jobs:
        if j["retry_ms"] is not None and "carried_over" not in j["flags"]:
            where = (j["repo"], j["run_id"], j["run_attempt"], j["job_id"])
            charges.append(("retries", j["retry_ms"], first_try_fails.get(where, set())))

    by_attempt: dict[tuple, list[dict]] = {}
    for j in jobs:
        by_attempt.setdefault((j["repo"], j["run_id"], j["run_attempt"]), []).append(j)
    for (repo, run_id, attempt), members in by_attempt.items():
        if attempt <= 1:
            continue
        culprits = set()
        for prev in by_attempt.get((repo, run_id, attempt - 1), []):
            culprits |= fails_by_job.get((prev["repo"], prev["run_id"], prev["run_attempt"], prev["job_id"]), set())
        if culprits:
            spent = 0
            for j in members:
                if "carried_over" not in j["flags"] and j["duration_ms"] is not None:
                    spent += j["duration_ms"]
            charges.append(("reruns", spent, culprits))

    rows = {who: {"attributed_ms": 0, "reruns": 0, "retries": 0} for who in flaky}
    totals = {"attributed_ms": 0, "reruns": 0, "retries": 0}
    for counter, spent, culprits in charges:
        if not culprits:
            continue
        given = shares(spent, list(culprits))
        flaky_here = [who for who in given if who in flaky]
        for who in flaky_here:
            rows[who][counter] += 1
            rows[who]["attributed_ms"] += given[who]
            totals["attributed_ms"] += given[who]
        if flaky_here:
            totals[counter] += 1
    totals["attributed_minutes"] = round(totals["attributed_ms"] / 60000, 2)

    per_test = []
    for who in sorted(rows, key=sort_key):
        repo, unit, name, subtest, variant = who
        row = {"name": name, "repo": repo, "subtest": subtest, "unit": unit, "variant": variant}
        row.update(rows[who])
        per_test.append(row)
    return {"format": "criba-cost/1", "per_test": per_test, "snapshot_sha256": snapshot_sha, "totals": totals}


def same(a, b) -> bool:
    """JSON equality where `true` is not `1`."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return a == b


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: recompute_cost.py <normalized> <flaky-report> <cost-report>", file=sys.stderr)
        return 2
    try:
        directory = model_dir(Path(argv[0]))
        jobs = load_jsonl(directory / "jobs.jsonl")
        # The cost only reads failures; keeping every result as a dict would
        # pass the 1 GiB of CONTRACT §1.
        results = [r for r in iter_jsonl(directory / "results.jsonl") if r["result"] == "fail"]
        snapshot = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
        flaky_report = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        report = json.loads(Path(argv[2]).read_text(encoding="utf-8"))
        flaky = {ident(e) for e in flaky_report["flaky"]}
        want = recompute(jobs, results, flaky, snapshot["manifest_sha256"])
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"FAIL: cannot read the inputs: {e}")
        return 1
    if not isinstance(report, dict):
        print("FAIL: the cost report is not an object")
        return 1

    problems = []
    for field in ("format", "snapshot_sha256"):
        if not same(report.get(field), want[field]):
            problems.append(f"{field}: report {report.get(field)!r}, recomputed {want[field]!r}")
    got_rows = report.get("per_test")
    if not isinstance(got_rows, list):
        problems.append("per_test is not a list")
    else:
        if len(got_rows) != len(want["per_test"]):
            problems.append(f"per_test: report has {len(got_rows)} entries, recomputed {len(want['per_test'])}")
        for i, (got, exp) in enumerate(zip(got_rows, want["per_test"])):
            if not same(got, exp):
                problems.append(f"per_test[{i}]: report {json.dumps(got, sort_keys=True, ensure_ascii=False)}, recomputed {json.dumps(exp, sort_keys=True, ensure_ascii=False)}")
    if not same(report.get("totals"), want["totals"]):
        problems.append(f"totals: report {json.dumps(report.get('totals'), sort_keys=True)}, recomputed {json.dumps(want['totals'], sort_keys=True)}")
    if set(report) != set(want):
        problems.append(f"keys: report {sorted(report)}, expected {sorted(want)}")

    for p in problems:
        print(f"FAIL: {p}")
    if problems:
        return 1
    print(f"PASS: {len(want['per_test'])} tests, {want['totals']['attributed_ms']} ms attributed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
