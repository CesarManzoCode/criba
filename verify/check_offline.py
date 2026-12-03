#!/usr/bin/env python3
"""C13: `criba run` works without network and is deterministic (CONTRACT §3, §16, D11).

Usage: check_offline.py <snapshot>

If `unshare -cn true` fails (no unprivileged user and network namespaces
here), it prints why and exits with 77. Otherwise it runs, twice, `unshare
-cn python3 -m criba run --snapshot <snapshot> --out <dir>` with a new
empty directory each time; inside the namespace only `lo` exists, so any
network access fails. It then compares the SHA-256 of every file of both
directories (by relative path). Exits with 0 only if both runs exited with
0, wrote every output of §3 and every file is byte-identical; with 1
otherwise, printing each difference.

It never imports criba: it runs it as a subprocess from the repository root.
"""

import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

OUTPUTS = (
    "normalized/runs.jsonl",
    "normalized/jobs.jsonl",
    "normalized/results.jsonl",
    "normalized/packages.jsonl",
    "normalized/changes.jsonl",
    "normalized/tree.json",
    "normalized/snapshot.json",
    "flaky-report.json",
    "selections.jsonl",
    "replay-report.json",
    "cost-report.json",
    "flaky-report.md",
    "replay-report.md",
)


def unshare_works() -> str | None:
    """None if `unshare -cn true` succeeds, else the reason it does not."""
    try:
        proc = subprocess.run(["unshare", "-cn", "true"], capture_output=True, text=True)
    except OSError as e:
        return f"unshare not available: {e}"
    if proc.returncode != 0:
        return f"unshare -cn true exited with {proc.returncode}: {proc.stderr.strip()}"
    return None


def digests(directory: Path) -> dict[str, str]:
    out = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[path.relative_to(directory).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def offline_run(snapshot: Path, out: Path) -> str | None:
    cmd = ["unshare", "-cn", sys.executable, "-m", "criba", "run", "--snapshot", str(snapshot), "--out", str(out)]
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return f"criba run exited with {proc.returncode}: {proc.stderr.strip()}"
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: check_offline.py <snapshot>", file=sys.stderr)
        return 2
    reason = unshare_works()
    if reason is not None:
        print(f"SKIP: {reason}")
        return 77
    snapshot = Path(argv[0]).resolve()
    problems = []
    with tempfile.TemporaryDirectory(prefix="criba-offline-") as tmp:
        dirs = [Path(tmp) / "a", Path(tmp) / "b"]
        for d in dirs:
            d.mkdir()
            error = offline_run(snapshot, d)
            if error is not None:
                problems.append(f"{d.name}: {error}")
        if not problems:
            first, second = digests(dirs[0]), digests(dirs[1])
            for name in OUTPUTS:
                if name not in first:
                    problems.append(f"missing output: {name}")
            for name in sorted(set(first) | set(second)):
                if first.get(name) != second.get(name):
                    problems.append(f"differs: {name}: {first.get(name)} != {second.get(name)}")
    for p in problems:
        print(f"FAIL: {p}")
    if problems:
        return 1
    print(f"OK: two offline runs, {len(first)} identical files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
