#!/usr/bin/env python3
"""C10: the totals of a replay report are exact and meet the thresholds
(CONTRACT §13, §16, D10).

Usage: recompute_replay.py <replay-report>

From `changes[]` alone it recomputes `totals` and `by_repo` (one entry per
repository that has a change): `changes`, `baseline_ms`, `saved_ms`,
`real_failures` and `escaped_failures` (number of keys), the changes with
at least one real failure and with at least one escape, `saving_ratio =
saved_ms / baseline_ms` and `escape_rate = changes_with_escape /
changes_with_real_failure`, both rounded to 6 decimals and 0 when the
denominator is 0. It also checks each change on its own: `saved_ms <=
baseline_ms` and every escaped key is one of its real failures.

It prints every difference and every threshold not met (`saving_ratio >=
0.20` and `escape_rate <= 0.10` in `totals`), and exits with 0 only if there
is none, with 1 otherwise or when the report cannot be read.

It never imports criba.
"""

import json
import sys
from pathlib import Path

MIN_SAVING_RATIO = 0.20
MAX_ESCAPE_RATE = 0.10

KEYS = (
    "baseline_ms",
    "changes",
    "changes_with_escape",
    "changes_with_real_failure",
    "escape_rate",
    "escaped_failures",
    "real_failures",
    "saved_ms",
    "saving_ratio",
)


def ratio(num: int, den: int) -> float:
    return round(num / den, 6) if den else 0.0


def recompute(changes: list[dict]) -> dict:
    baseline = sum(c["baseline_ms"] for c in changes)
    saved = sum(c["saved_ms"] for c in changes)
    with_real = sum(1 for c in changes if len(c["real_failures"]) > 0)
    with_escape = sum(1 for c in changes if len(c["escaped"]) > 0)
    return {
        "baseline_ms": baseline,
        "changes": len(changes),
        "changes_with_escape": with_escape,
        "changes_with_real_failure": with_real,
        "escape_rate": ratio(with_escape, with_real),
        "escaped_failures": sum(len(c["escaped"]) for c in changes),
        "real_failures": sum(len(c["real_failures"]) for c in changes),
        "saved_ms": saved,
        "saving_ratio": ratio(saved, baseline),
    }


def same(a, b) -> bool:
    """Equal as JSON values: numbers compare by value, booleans are not
    numbers."""
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    return False


def compare(label: str, reported, want: dict) -> list[str]:
    if not isinstance(reported, dict):
        return [f"{label}: missing or not an object"]
    out = []
    for key in KEYS:
        if key not in reported:
            out.append(f"{label}.{key}: missing, recomputed {want[key]!r}")
        elif not same(reported[key], want[key]):
            out.append(f"{label}.{key}: reported {reported[key]!r}, recomputed {want[key]!r}")
    for key in sorted(set(reported) - set(KEYS)):
        out.append(f"{label}.{key}: unexpected field")
    return out


def change_problems(i: int, change: dict) -> list[str]:
    if not isinstance(change, dict):
        return [f"changes[{i}]: not an object"]
    if not isinstance(change.get("repo"), str):
        return [f"changes[{i}]: repo is not a string"]
    label = f"changes[{i}] {change.get('repo')} {change.get('tested_sha')}"
    out = []
    for key in ("baseline_ms", "saved_ms"):
        value = change.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            out.append(f"{label}: {key} is not a non-negative integer: {value!r}")
    if not out and change["saved_ms"] > change["baseline_ms"]:
        out.append(f"{label}: saved_ms {change['saved_ms']} is greater than baseline_ms {change['baseline_ms']}")
    real = change.get("real_failures")
    escaped = change.get("escaped")
    if not isinstance(real, list) or not isinstance(escaped, list):
        out.append(f"{label}: real_failures and escaped must be lists")
        return out
    real_keys = [json.dumps(k, sort_keys=True) for k in real]
    for k in escaped:
        if json.dumps(k, sort_keys=True) not in real_keys:
            out.append(f"{label}: escaped key is not a real failure: {json.dumps(k, sort_keys=True)}")
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: recompute_replay.py <replay-report>", file=sys.stderr)
        return 2
    try:
        report = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
        changes = report["changes"]
        if not isinstance(changes, list):
            raise TypeError("changes is not a list")
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"FAIL: cannot read the replay report: {e}")
        return 1

    problems = []
    for i, change in enumerate(changes):
        problems.extend(change_problems(i, change))
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        print(f"differences: {len(problems)}")
        return 1

    totals = recompute(changes)
    problems.extend(compare("totals", report.get("totals"), totals))
    by_repo = report.get("by_repo")
    if not isinstance(by_repo, dict):
        problems.append("by_repo: missing or not an object")
        by_repo = {}
    repos = sorted({c["repo"] for c in changes})
    for repo in repos:
        if repo not in by_repo:
            problems.append(f"by_repo.{repo}: missing")
            continue
        problems.extend(compare(f"by_repo.{repo}", by_repo[repo], recompute([c for c in changes if c["repo"] == repo])))
    for repo in sorted(set(by_repo) - set(repos)):
        problems.append(f"by_repo.{repo}: no change of this repository")

    thresholds = []
    if totals["saving_ratio"] < MIN_SAVING_RATIO:
        thresholds.append(f"saving_ratio {totals['saving_ratio']} < {MIN_SAVING_RATIO}")
    if totals["escape_rate"] > MAX_ESCAPE_RATE:
        thresholds.append(f"escape_rate {totals['escape_rate']} > {MAX_ESCAPE_RATE}")

    for p in problems:
        print(f"FAIL {p}")
    for t in thresholds:
        print(f"FAIL threshold: {t}")
    print(f"differences: {len(problems)}")
    print(f"thresholds_not_met: {len(thresholds)}")
    print(
        f"totals: changes {totals['changes']}, saving_ratio {totals['saving_ratio']}, "
        f"escape_rate {totals['escape_rate']} ({totals['changes_with_escape']} of {totals['changes_with_real_failure']})"
    )
    return 0 if not problems and not thresholds else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
