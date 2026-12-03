"""Cost of flakiness (CONTRACT §14).

Reads `jobs.jsonl`, `results.jsonl` and `snapshot.json` of a normalized
model and the identities of a `flaky-report.json`. Two kinds of event cost
CI time:

- Internal retry: a job that is not carried over and has `retry_ms`. Its
  cost `retry_ms` is split among the identities with a `fail` with
  `retry_attempt` 1 in that job.
- Rerun: attempt `m > 1` of a run whose attempt `m - 1` has at least one
  `fail`. Its cost is the sum of `duration_ms` of the jobs of attempt `m`
  that are not carried over (a null `duration_ms` counts as 0), split among
  the identities with a `fail` in the jobs of attempt `m - 1`.

Every result counts here, whatever the flags of its job: the cost is the
time CI spent, not an observation of the test.

Exact split: cost `C` among `k` identities in identity order; each gets
`C // k` and the first `C % k` get 1 ms more. Only the share of flaky
identities is attributed. `per_test` lists every flaky identity of the
report, also those with no cost; `retries` and `reruns` of a test count the
events whose split includes it, and the totals count the events with at
least one flaky identity.
"""

import json
from pathlib import Path

from criba.detect import resolve_normalized

FORMAT = "criba-cost/1"
FLAKY_FORMAT = "criba-flaky/1"


class CostError(Exception):
    pass


def _read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _identity_order(identity: tuple) -> tuple:
    repo, unit, name, subtest, variant = identity
    return (repo, unit, name, subtest is not None, subtest or "", variant)


def _identity(r: dict) -> tuple:
    return (r["repo"], r["unit"], r["name"], r["subtest"], r["variant"])


def split(cost: int, k: int) -> list[int]:
    """Shares of `cost` among `k` ordered identities (§14)."""
    base, rest = divmod(cost, k)
    return [base + 1 if i < rest else base for i in range(k)]


def events(jobs: list[dict], results: list[dict]) -> list[tuple[str, int, list[tuple]]]:
    """`(kind, cost_ms, identities)` of every retry and rerun, in a fixed
    order: retries by job, then reruns by run and attempt."""
    job_fails: dict[tuple, set] = {}
    job_retry_fails: dict[tuple, set] = {}
    for r in results:
        if r["result"] != "fail":
            continue
        key = (r["repo"], r["job_id"])
        job_fails.setdefault(key, set()).add(_identity(r))
        if r["retry_attempt"] == 1:
            job_retry_fails.setdefault(key, set()).add(_identity(r))

    ordered = sorted(jobs, key=lambda j: (j["repo"], j["run_id"], j["run_attempt"], j["job_id"]))
    out = []
    for j in ordered:
        if j["retry_ms"] is None or "carried_over" in j["flags"]:
            continue
        ids = sorted(job_retry_fails.get((j["repo"], j["job_id"]), set()), key=_identity_order)
        out.append(("retry", j["retry_ms"], ids))

    attempts: dict[tuple, list[dict]] = {}
    for j in ordered:
        attempts.setdefault((j["repo"], j["run_id"], j["run_attempt"]), []).append(j)
    for repo, run_id, m in sorted(attempts):
        if m < 2:
            continue
        failed = set()
        for j in attempts.get((repo, run_id, m - 1), []):
            failed |= job_fails.get((j["repo"], j["job_id"]), set())
        if not failed:
            continue
        cost = sum(j["duration_ms"] or 0 for j in attempts[(repo, run_id, m)] if "carried_over" not in j["flags"])
        out.append(("rerun", cost, sorted(failed, key=_identity_order)))
    return out


def cost(normalized_dir: Path | str, flaky_report: dict) -> dict:
    """The `cost-report.json` object of the model in `normalized_dir`."""
    directory = resolve_normalized(normalized_dir)
    try:
        snapshot = json.loads((directory / "snapshot.json").read_text(encoding="utf-8"))
        jobs = _read_jsonl(directory / "jobs.jsonl")
        results = _read_jsonl(directory / "results.jsonl")
    except (OSError, json.JSONDecodeError) as e:
        raise CostError(f"cannot read the normalized model: {e}") from e
    if flaky_report.get("format") != FLAKY_FORMAT:
        raise CostError(f"the flaky report is not {FLAKY_FORMAT}")
    if flaky_report.get("snapshot_sha256") != snapshot.get("manifest_sha256"):
        raise CostError("the flaky report belongs to another snapshot")

    flaky = {_identity(f) for f in flaky_report["flaky"]}
    per: dict[tuple, dict[str, int]] = {i: {"attributed_ms": 0, "reruns": 0, "retries": 0} for i in flaky}
    totals = {"attributed_ms": 0, "reruns": 0, "retries": 0}
    for kind, cost_ms, ids in events(jobs, results):
        if not ids:
            continue
        counter = "retries" if kind == "retry" else "reruns"
        hit = False
        for identity, share in zip(ids, split(cost_ms, len(ids))):
            if identity in per:
                per[identity][counter] += 1
                per[identity]["attributed_ms"] += share
                totals["attributed_ms"] += share
                hit = True
        if hit:
            totals[counter] += 1

    per_test = []
    for identity in sorted(per, key=_identity_order):
        repo, unit, name, subtest, variant = identity
        per_test.append(dict(per[identity], name=name, repo=repo, subtest=subtest, unit=unit, variant=variant))
    totals["attributed_minutes"] = round(totals["attributed_ms"] / 60000, 2)
    return {"format": FORMAT, "per_test": per_test, "snapshot_sha256": snapshot["manifest_sha256"], "totals": totals}
