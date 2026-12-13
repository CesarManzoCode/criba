#!/usr/bin/env python3
"""C7: every flakiness evidence holds against the normalized model (CONTRACT §7, §10, §16).

Usage: check_evidence.py <normalized> <flaky-report>

`<normalized>` is the `normalized/` folder or the folder that contains it.
For each evidence of each entry of `flaky`, it checks against
`results.jsonl` and `jobs.jsonl`:

- every observation is a record of `results.jsonl` exactly: same repo,
  run, attempt, job, partition, `retry_attempt`, `result`, `inferred`,
  `log_line`, identity `(repo, unit, name, subtest, variant)` of the entry,
  and the `tested_sha` and variant of the evidence;
- the job of every observation exists in `jobs.jsonl` with that run and
  attempt and is usable (none of `carried_over`, `cancelled`, `no_log`,
  `no_test_results`, `truncated`, `mass_failure`);
- there is at least one `pass` and one `fail`;
- the `kind` holds: `retry_pass` = one job, fails with `retry_attempt` 1 and
  passes with `retry_attempt` 2; `rerun_pass` = one run, every fail has a
  pass in a later attempt and every pass a fail in an earlier one;
  `same_commit` = every fail has a pass in another job and every pass a
  fail in another job (the shared `tested_sha` is checked per observation).

An evidence that breaks any rule is false. An entry is marked without
evidence when fewer than `params.min_distinct_commits` distinct
`tested_sha` have a valid evidence. It prints both counts and exits with 0
only if both are 0, with 1 otherwise or when a file cannot be read.

It never imports criba and does not reuse the detector's code.
"""

import json
import sys
from pathlib import Path

UNUSABLE = {"carried_over", "cancelled", "no_log", "no_test_results", "truncated", "mass_failure"}
KINDS = {"retry_pass", "rerun_pass", "same_commit"}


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


def result_key(repo, run_id, run_attempt, job_id, partition, retry_attempt, result, inferred, log_line, unit, name, subtest, variant, tested_sha) -> str:
    # Booleans and integers stay distinct in JSON text (`true` is not `1`).
    return json.dumps(
        [repo, run_id, run_attempt, job_id, partition, retry_attempt, result, inferred, log_line, unit, name, subtest, variant, tested_sha]
    )


def kind_problem(kind: str, obs: list[dict]) -> str | None:
    fails = [o for o in obs if o["result"] == "fail"]
    passes = [o for o in obs if o["result"] == "pass"]
    if kind == "retry_pass":
        if len({o["job_id"] for o in obs}) != 1:
            return "retry_pass spans more than one job"
        if any(o["retry_attempt"] != 1 for o in fails) or any(o["retry_attempt"] != 2 for o in passes):
            return "retry_pass needs fails at retry_attempt 1 and passes at retry_attempt 2"
        return None
    if kind == "rerun_pass":
        if len({o["run_id"] for o in obs}) != 1:
            return "rerun_pass spans more than one run"
        for f in fails:
            if not any(p["run_attempt"] > f["run_attempt"] for p in passes):
                return f"fail of job {f['job_id']} has no pass in a later attempt"
        for p in passes:
            if not any(f["run_attempt"] < p["run_attempt"] for f in fails):
                return f"pass of job {p['job_id']} has no fail in an earlier attempt"
        return None
    if kind == "same_commit":
        for f in fails:
            if not any(p["job_id"] != f["job_id"] for p in passes):
                return f"fail of job {f['job_id']} has no pass in another job"
        for p in passes:
            if not any(f["job_id"] != p["job_id"] for f in fails):
                return f"pass of job {p['job_id']} has no fail in another job"
        return None
    return f"unknown kind {kind!r}"


def evidence_problem(entry: dict, ev: dict, known: set, jobs: dict) -> str | None:
    if ev.get("kind") not in KINDS:
        return f"unknown kind {ev.get('kind')!r}"
    if ev["repo"] != entry["repo"] or ev["variant"] != entry["variant"]:
        return "repo or variant differs from the entry"
    obs = ev["observations"]
    for o in obs:
        key = result_key(
            ev["repo"], o["run_id"], o["run_attempt"], o["job_id"], o["partition"], o["retry_attempt"], o["result"], o["inferred"],
            o["log_line"], entry["unit"], entry["name"], entry["subtest"], ev["variant"], ev["tested_sha"],
        )
        if key not in known:
            return f"observation not in results.jsonl: {json.dumps(o, sort_keys=True)}"
        job = jobs.get((ev["repo"], o["job_id"]))
        if job is None or job["run_id"] != o["run_id"] or job["run_attempt"] != o["run_attempt"]:
            return f"job {o['job_id']} not in jobs.jsonl with that run and attempt"
        bad = UNUSABLE & set(job["flags"])
        if bad:
            return f"job {o['job_id']} is not usable ({', '.join(sorted(bad))})"
    results = {o["result"] for o in obs}
    if "pass" not in results or "fail" not in results:
        return "needs at least one pass and one fail"
    return kind_problem(ev["kind"], obs)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_evidence.py <normalized> <flaky-report>", file=sys.stderr)
        return 2
    try:
        directory = model_dir(Path(argv[0]))
        report = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        flaky = report["flaky"]
        needed = report["params"]["min_distinct_commits"]
        # Only the rows of the observed identities are kept: the whole
        # results.jsonl does not fit in the 1 GiB of CONTRACT §1 as dicts.
        identities = {
            json.dumps([e.get(k) for k in ("repo", "unit", "name", "subtest", "variant")]) for e in flaky if isinstance(e, dict)
        }
        known = set()
        for r in iter_jsonl(directory / "results.jsonl"):
            if json.dumps([r["repo"], r["unit"], r["name"], r["subtest"], r["variant"]]) in identities:
                known.add(
                    result_key(
                        r["repo"], r["run_id"], r["run_attempt"], r["job_id"], r["partition"], r["retry_attempt"], r["result"],
                        r["inferred"], r["log_line"], r["unit"], r["name"], r["subtest"], r["variant"], r["tested_sha"],
                    )
                )
        job_rows = load_jsonl(directory / "jobs.jsonl")
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"FAIL: cannot read the inputs: {e}")
        return 1

    jobs = {(j["repo"], j["job_id"]): j for j in job_rows}

    false_evidence = 0
    without_evidence = 0
    for entry in flaky:
        label = json.dumps([entry.get("repo"), entry.get("unit"), entry.get("name"), entry.get("subtest"), entry.get("variant")], ensure_ascii=False)
        valid_commits = set()
        for i, ev in enumerate(entry.get("evidence") or []):
            try:
                problem = evidence_problem(entry, ev, known, jobs)
            except (KeyError, TypeError) as e:
                problem = f"malformed evidence: {e!r}"
            if problem is None:
                valid_commits.add(ev["tested_sha"])
            else:
                false_evidence += 1
                print(f"false evidence {label} #{i}: {problem}")
        if len(valid_commits) < max(needed, 1):
            without_evidence += 1
            print(f"flaky without evidence {label}")

    print(f"false_evidence: {false_evidence}")
    print(f"flaky_without_evidence: {without_evidence}")
    return 0 if false_evidence == 0 and without_evidence == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
