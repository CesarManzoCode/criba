"""Parser of `go test -v` job logs (CONTRACT §8.1, §8.3).

The log is read line by line; only `\\n` splits lines, so `log_line` is the
1-based line number of the stored log. Each line is read without its line
end, the BOM, GitHub's timestamp prefix (`^\\S+Z `) and ANSI escape
sequences. Lines that are not test or package results (linters run in
parallel by `make -j`, test output, workflow lines) are ignored.

- A result line `--- PASS|FAIL|SKIP: <name> (<s>s)`, with any indentation,
  is pending until the next package line `ok  <pkg> <s>s` or
  `FAIL <pkg> <s>s` (with `-p 1` packages run one after another); the
  package gives the `unit` of every pending result. GitHub's secret
  masking can replace the end of a result line with `***`
  (`--- PASS: TestX/***`): such a line is still a result, with the name as
  printed and `duration_ms` null.
- Results still pending at the end of the log are dropped and the job is
  `truncated`. A log without any result line is `no_test_results`.
- More than 20 failed top-level tests (no subtest) make the job
  `mass_failure`.
"""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

MASS_FAILURE_THRESHOLD = 20

_TIMESTAMP = re.compile(r"^\S+Z ")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_RESULT = re.compile(r"^(\s*)--- (PASS|FAIL|SKIP): (\S+)(?: \((\d+\.\d+)s\))?$")
_PACKAGE = re.compile(r"^(ok|FAIL)\s+(\S+)\s+(\d+(?:\.\d+)?)s(?:\s.*)?$")
_NO_TEST_FILES = re.compile(r"^\?\s+(\S+)\s+\[no test files\]$")


@dataclass
class GoLog:
    """What a Go job log says.

    `results`: §7 `results` records without the job fields (`repo`,
    `run_id`, `run_attempt`, `job_id`, `tested_sha`), in order of appearance.
    `packages`: `{"unit", "result" (ok|fail), "duration_ms", "log_line"}` of
    each package line, in order. `no_test_files`: units of `?   <pkg>
    [no test files]` lines, in order.
    """

    results: list[dict] = field(default_factory=list)
    packages: list[dict] = field(default_factory=list)
    no_test_files: list[str] = field(default_factory=list)
    truncated: bool = False
    no_test_results: bool = False
    top_level_failures: int = 0

    @property
    def mass_failure(self) -> bool:
        return self.top_level_failures > MASS_FAILURE_THRESHOLD

    @property
    def flags(self) -> list[str]:
        """The §7 job flags this log sets, sorted."""
        flags = []
        if self.mass_failure:
            flags.append("mass_failure")
        if self.no_test_results:
            flags.append("no_test_results")
        if self.truncated:
            flags.append("truncated")
        return flags


def seconds_to_ms(seconds: str) -> int:
    """`"10.04"` → 10040; exact decimal arithmetic, halves round up."""
    return int((Decimal(seconds) * 1000).to_integral_value(rounding=ROUND_HALF_UP))


def unit_of(package: str, go_module: str) -> str:
    """Package path without the `go_module/` prefix; `.` for the module root.
    A package outside the module keeps its full path."""
    if package == go_module:
        return "."
    prefix = go_module + "/"
    return package[len(prefix):] if package.startswith(prefix) else package


def _lines(text: bytes | str):
    """`(1-based number, content)` of each line, content cleaned as above."""
    if isinstance(text, bytes):
        raw = text.split(b"\n")
        if raw and raw[-1] == b"":
            raw.pop()
        decoded = (line.decode("utf-8", errors="replace") for line in raw)
    else:
        decoded = text.split("\n")
        if decoded and decoded[-1] == "":
            decoded.pop()
    for number, line in enumerate(decoded, 1):
        line = line.rstrip("\r")
        if line.startswith("﻿"):
            line = line[1:]
        line = _TIMESTAMP.sub("", line, count=1)
        if "\x1b" in line:
            line = _ANSI.sub("", line)
        yield number, line


def parse_go_log(text: bytes | str, variant: str, go_module: str, partition: int | None = None) -> GoLog:
    log = GoLog()
    pending: list[dict] = []
    seen_result = False
    for number, line in _lines(text):
        m = _RESULT.match(line)
        if m:
            seen_result = True
            name = m.group(3)
            subtest = name.split("/", 1)[1] if "/" in name else None
            pending.append(
                {
                    "duration_ms": seconds_to_ms(m.group(4)) if m.group(4) else None,
                    "inferred": False,
                    "log_line": number,
                    "name": name,
                    "partition": partition,
                    "result": m.group(2).lower(),
                    "retry_attempt": 1,
                    "subtest": subtest,
                    "unit": None,
                    "variant": variant,
                }
            )
            continue
        m = _PACKAGE.match(line)
        if m:
            unit = unit_of(m.group(2), go_module)
            log.packages.append(
                {
                    "duration_ms": seconds_to_ms(m.group(3)),
                    "log_line": number,
                    "result": m.group(1).lower(),
                    "unit": unit,
                }
            )
            for record in pending:
                record["unit"] = unit
            log.results.extend(pending)
            pending = []
            continue
        m = _NO_TEST_FILES.match(line)
        if m:
            log.no_test_files.append(unit_of(m.group(1), go_module))
    log.truncated = bool(pending)
    log.no_test_results = not seen_result
    log.top_level_failures = sum(1 for r in log.results if r["result"] == "fail" and r["subtest"] is None)
    return log
