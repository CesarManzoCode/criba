#!/usr/bin/env python3
"""C3/C4: compare `criba parse-log` with the golden files (CONTRACT §15, §16).

Usage: compare_golden.py {go|exunit} [DIR]   (DIR defaults to fixtures/<lang>)

For each job of `DIR/fixtures.json` (`{"<job_id>": {"repo", "job_name",
"variant", "partition"}}`) it runs `python3 -m criba parse-log` on
`DIR/<job_id>.log.xz`, keeps the golden fields of each record and compares
them with `DIR/<job_id>.golden.jsonl`, exactly and in order. Prints the first
difference and exits with 1, or exits with 0 if everything matches.

It never imports criba: it runs it as a subprocess from the repository root.
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FIELDS = {
    "go": ("name", "subtest", "variant", "result", "duration_ms", "unit"),
    "exunit": ("name", "subtest", "variant", "partition", "result", "retry_attempt", "inferred", "unit"),
}


def project(record: dict, fields) -> dict:
    return {f: record.get(f, "<missing>") for f in fields}


def read_jsonl(text: str) -> list[dict]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def compare_job(lang: str, directory: Path, job_id: str, meta: dict) -> str | None:
    """None if the job matches its golden file, else the first difference."""
    log = directory / f"{job_id}.log.xz"
    golden = directory / f"{job_id}.golden.jsonl"
    cmd = [sys.executable, "-m", "criba", "parse-log", "--lang", lang, "--variant", meta["variant"]]
    if meta.get("partition") is not None:
        cmd += ["--partition", str(meta["partition"])]
    cmd.append(str(log.resolve()))
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return f"job {job_id}: parse-log exited with {proc.returncode}: {proc.stderr.strip()}"
    try:
        got = [project(r, FIELDS[lang]) for r in read_jsonl(proc.stdout)]
    except json.JSONDecodeError as e:
        return f"job {job_id}: parse-log printed invalid JSON: {e}"
    try:
        want = [project(r, FIELDS[lang]) for r in read_jsonl(golden.read_text(encoding="utf-8"))]
    except (OSError, json.JSONDecodeError) as e:
        return f"job {job_id}: cannot read {golden.name}: {e}"
    for i, (g, w) in enumerate(zip(got, want), 1):
        if g != w:
            return f"job {job_id}: record {i} differs\n  expected {json.dumps(w, sort_keys=True)}\n  got      {json.dumps(g, sort_keys=True)}"
    if len(got) != len(want):
        extra = got[len(want)] if len(got) > len(want) else want[len(got)]
        side = "unexpected" if len(got) > len(want) else "missing"
        return f"job {job_id}: expected {len(want)} records, got {len(got)}; first {side}: {json.dumps(extra, sort_keys=True)}"
    return None


def main(argv: list[str]) -> int:
    if not 1 <= len(argv) <= 2 or argv[0] not in FIELDS:
        print("usage: compare_golden.py {go|exunit} [DIR]", file=sys.stderr)
        return 2
    lang = argv[0]
    directory = Path(argv[1]) if len(argv) == 2 else ROOT / "fixtures" / lang
    try:
        jobs = json.loads((directory / "fixtures.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"FAIL: cannot read fixtures.json: {e}")
        return 1
    if not jobs:
        print("FAIL: fixtures.json lists no jobs")
        return 1
    for job_id in sorted(jobs):
        diff = compare_job(lang, directory, job_id, jobs[job_id])
        if diff is not None:
            print(f"FAIL: {diff}")
            return 1
    print(f"OK: {len(jobs)} jobs match their golden files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
