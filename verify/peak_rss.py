#!/usr/bin/env python3
"""C14: peak resident memory of `make accept` (CONTRACT §16, D10, D11).

Usage: peak_rss.py <time-file> <limit-KiB>

Reads the line `Maximum resident set size (kbytes): N` that GNU time `-v`
writes and prints `PASS C14: ...` if N is at most the limit, or `FAIL C14:
...` if it is over it or the line cannot be read. Exits with 0 on PASS and
with 1 on FAIL.

It never imports criba.
"""

import re
import sys

PATTERN = re.compile(r"^\s*Maximum resident set size \(kbytes\):\s*(\d+)\s*$")


def peak_kib(text: str) -> int | None:
    for line in text.splitlines():
        m = PATTERN.match(line)
        if m:
            return int(m.group(1))
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not argv[1].isdigit():
        print("usage: peak_rss.py <time-file> <limit-KiB>", file=sys.stderr)
        return 2
    limit = int(argv[1])
    try:
        with open(argv[0], encoding="utf-8", errors="replace") as f:
            peak = peak_kib(f.read())
    except OSError as e:
        print(f"FAIL C14: cannot read {argv[0]}: {e}")
        return 1
    if peak is None:
        print(f"FAIL C14: no 'Maximum resident set size (kbytes)' line in {argv[0]}")
        return 1
    if peak > limit:
        print(f"FAIL C14: peak RSS {peak} KiB > {limit} KiB")
        return 1
    print(f"PASS C14: peak RSS {peak} KiB <= {limit} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
