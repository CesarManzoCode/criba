#!/usr/bin/env python3
"""Single acceptance command: criteria C3 to C13 (CONTRACT §16).

Usage: accept.py   (from `make accept`, which adds C14 with peak_rss.py)

Runs, in this order and as subprocesses:

- C3 `compare_golden.py go` and C4 `compare_golden.py exunit`;
- C5 `check_seeded.py`;
- C8 `python3 -m criba run --snapshot snapshots/real --out out/accept/real`
  (the folder is emptied first) and `validate_schema.py` of
  `flaky-report.json` and `replay-report.json`;
- on those outputs: C6 `validate_schema.py` of the three JSON reports, C7
  `check_evidence.py`, C9 `check_selection.py`, C10 `recompute_replay.py`;
- C11 `check_no_leak.py snapshots/real`;
- C12 `recompute_cost.py` on the outputs of C8;
- C13 `check_offline.py snapshots/real`.

It prints one line per criterion, in the order C3 to C13: `PASS C<n>`,
`FAIL C<n>: <reason>` (the last line the script printed) or `SKIP C<n>: 77`
when the script exits with 77. Criteria that read the outputs of C8 fail if
`criba run` failed. Exits with 0 only if there is no `FAIL`.

It never imports criba.
"""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "verify"
SNAPSHOT = ROOT / "snapshots" / "real"
OUT = ROOT / "out" / "accept" / "real"
SCHEMAS = ROOT / "schemas"

REPORTS = ("flaky-report", "replay-report", "cost-report")
SKIP_CODE = 77
REASON_CHARS = 300


def reason_of(output: str, code: int) -> str:
    """The last non-empty line a script printed, or its exit code."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    text = lines[-1] if lines else f"exited with {code}"
    return text if len(text) <= REASON_CHARS else text[: REASON_CHARS - 3] + "..."


def call(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, *cmd], cwd=ROOT, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def script(name: str, *args) -> tuple[int, str]:
    return call([str(VERIFY / name), *map(str, args)])


def first_failure(steps: list[tuple[int, str]]) -> tuple[int, str]:
    """(0, "") if every step exited with 0, else the first step that did not."""
    for code, output in steps:
        if code != 0:
            return code, output
    return 0, ""


def line(criterion: str, code: int, output: str) -> str:
    if code == 0:
        return f"PASS {criterion}"
    if code == SKIP_CODE:
        return f"SKIP {criterion}: {SKIP_CODE}"
    return f"FAIL {criterion}: {reason_of(output, code)}"


def run_c8() -> tuple[int, str]:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    code, output = call(["-m", "criba", "run", "--snapshot", str(SNAPSHOT), "--out", str(OUT)])
    if code != 0:
        return (code if code != SKIP_CODE else 1), output
    return first_failure(
        [script("validate_schema.py", SCHEMAS / f"{r}.schema.json", OUT / f"{r}.json") for r in ("flaky-report", "replay-report")]
    )


def main() -> int:
    results: dict[int, tuple[int, str]] = {}
    results[3] = script("compare_golden.py", "go")
    results[4] = script("compare_golden.py", "exunit")
    results[5] = script("check_seeded.py")
    results[8] = run_c8()
    have_outputs = (OUT / "flaky-report.json").exists() and (OUT / "normalized").is_dir()
    no_outputs = (1, f"no outputs of criba run in {OUT.relative_to(ROOT)} (C8)")
    normalized = OUT / "normalized"
    flaky = OUT / "flaky-report.json"
    if have_outputs:
        results[6] = first_failure([script("validate_schema.py", SCHEMAS / f"{r}.schema.json", OUT / f"{r}.json") for r in REPORTS])
        results[7] = script("check_evidence.py", normalized, flaky)
        results[9] = script("check_selection.py", normalized, OUT / "selections.jsonl")
        results[10] = script("recompute_replay.py", OUT / "replay-report.json")
    else:
        for n in (6, 7, 9, 10):
            results[n] = no_outputs
    results[11] = script("check_no_leak.py", SNAPSHOT)
    results[12] = script("recompute_cost.py", normalized, flaky, OUT / "cost-report.json") if have_outputs else no_outputs
    results[13] = script("check_offline.py", SNAPSHOT)

    lines = [line(f"C{n}", *results[n]) for n in sorted(results)]
    for text in lines:
        print(text, flush=True)
    return 1 if any(text.startswith("FAIL") for text in lines) else 0


if __name__ == "__main__":
    sys.exit(main())
