"""Parser of ExUnit job logs of realtime (CONTRACT §8.2, §8.3).

realtime runs `mix test` without `--trace` through `run_tests_with_retry.sh`:
a dot per passed test, a numbered block per failure, and, if the first pass
exits with code 2, one retry with `mix test --failed`. Only `\\n` splits
lines, so `log_line` is the 1-based line number of the stored log. Each line
is read without its line end, the BOM, GitHub's timestamp prefix
(`^\\S+Z `, kept apart for `retry_ms`) and ANSI escape sequences.

- Attempt 1 is everything before the line `retrying only the failed tests`;
  attempt 2 is everything after it.
- A failure header `N) test ... (Module)` (or `doctest ...`) gives a `fail`
  record: `name` = `"<Module> <test ...>"`, `subtest` = the text after
  `Parameters: ` on the next line or null, `unit` = the first
  `test/...exs:N` line of the block or `"?"`. A module failure
  `N) Module: failure on setup_all callback ...` gives
  `name = "<Module> setup_all"` and the test file that defines the module
  according to the reference tree, or `"?"`. A block ends at the next
  header, `Finished in`, the summary or the retry line, so output logged
  inside a block is never read as a result.
- Attempt 2: its failures are `fail` with `retry_attempt` 2; each attempt 1
  failure that does not fail again is `pass`, `retry_attempt` 2,
  `inferred`, at the line of the attempt 2 summary. If attempt 2 prints
  `There are no tests to run` (or the script says `Retry selected no
  tests`), it has no records and the job is `retry_inconclusive`.
- `summary` comes from the first `Finished in` and summary line of attempt
  1; `retry_ms` is the time between the retry line and the next `Retry
  passed`, `Retry also failed` or `Retry selected no tests` line.
- The pass inferred **between jobs** of the same commit and partition is
  not done here: it belongs to normalization.
"""

import calendar
import re
from dataclasses import dataclass, field

from criba.parse_go import seconds_to_ms

MASS_FAILURE_THRESHOLD = 20

_TIMESTAMP = re.compile(r"^(\S+Z) ")
_TIME = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d+))?Z$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_TEST_FAILURE = re.compile(r"^\s+(\d+)\) ((?:doc)?test .+) \(([A-Za-z0-9_.]+)\)$")
_MODULE_FAILURE = re.compile(r"^\s+(\d+)\) ([A-Z][A-Za-z0-9_.]*): failure on setup_all callback")
_PARAMETERS = re.compile(r"^\s+Parameters: (.*)$")
_LOCATION = re.compile(r"^\s+(test/\S+\.exs):\d+$")
_FINISHED = re.compile(r"^Finished in (\d+(?:\.\d+)?) seconds?\b")
_SUMMARY = re.compile(
    r"^(?:(\d+) doctests?, )?"
    r"(?:\d+ propert(?:y|ies), )?"
    r"(\d+) tests?, (\d+) failures?"
    r"(?:, \d+ invalid)?(?:, \d+ skipped)?"
    r"(?: \((\d+) excluded\))?$"
)
_RUNNING = "Running ExUnit"
_NO_TESTS = "There are no tests to run"
_RETRY_START = "retrying only the failed tests"
_RETRY_SELECTED_NONE = "Retry selected no tests"
_RETRY_END = ("Retry passed", "Retry also failed", _RETRY_SELECTED_NONE)


@dataclass
class ExUnitLog:
    """What an ExUnit job log says.

    `results`: §7 `results` records without the job fields (`repo`,
    `run_id`, `run_attempt`, `job_id`, `tested_sha`), in order of appearance.
    `summary`: `{tests, failures, excluded, doctests, finished_ms}` of
    attempt 1, or None if attempt 1 printed no summary; `summary_line` is
    the `log_line` of that summary (normalization uses it for passes
    inferred between jobs). `retry_ms`: see the module docstring.
    """

    results: list[dict] = field(default_factory=list)
    summary: dict | None = None
    summary_line: int | None = None
    retry_ms: int | None = None
    retried: bool = False
    retry_inconclusive: bool = False
    truncated: bool = False
    no_test_results: bool = False

    @property
    def mass_failure(self) -> bool:
        return self.summary is not None and self.summary["failures"] > MASS_FAILURE_THRESHOLD

    @property
    def flags(self) -> list[str]:
        """The §7 job flags this log sets, sorted."""
        flags = []
        if self.mass_failure:
            flags.append("mass_failure")
        if self.no_test_results:
            flags.append("no_test_results")
        if self.retry_inconclusive:
            flags.append("retry_inconclusive")
        if self.truncated:
            flags.append("truncated")
        return flags


def timestamp_ticks(stamp: str) -> int | None:
    """`2026-11-20T00:31:46.7541773Z` → 100 ns ticks since the epoch."""
    m = _TIME.match(stamp)
    if not m:
        return None
    seconds = calendar.timegm(tuple(int(m.group(i)) for i in range(1, 7)) + (0, 0, 0))
    fraction = (m.group(7) or "")[:7].ljust(7, "0")
    return seconds * 10_000_000 + int(fraction)


def underscore(module: str) -> str:
    """Elixir's `Macro.underscore`: `Realtime.GenRpcPubSubTest` →
    `realtime/gen_rpc_pub_sub_test`."""
    parts = []
    for part in module.split("."):
        part = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", part)
        part = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", part)
        parts.append(part.lower())
    return "/".join(parts)


def module_test_file(module: str, tree: dict | None) -> str:
    """The test file that defines `module` according to the §5.3 index:
    `test/<underscored module>.exs` if it is in `files`, else the only test
    file whose `ex_refs` lists the module, else `"?"`."""
    if not tree:
        return "?"
    candidate = f"test/{underscore(module)}.exs"
    if candidate in set(tree.get("files", ())):
        return candidate
    refs = tree.get("ex_refs", {})
    holders = sorted(path for path, modules in refs.items() if module in modules)
    return holders[0] if len(holders) == 1 else "?"


def _lines(text: bytes | str):
    """`(1-based number, timestamp or None, content)` of each line."""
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
        stamp = None
        m = _TIMESTAMP.match(line)
        if m:
            stamp = m.group(1)
            line = line[m.end():]
        if "\x1b" in line:
            line = _ANSI.sub("", line)
        yield number, stamp, line


def _record(name: str, unit: str, number: int, variant: str, partition: int | None) -> dict:
    return {
        "duration_ms": None,
        "inferred": False,
        "log_line": number,
        "name": name,
        "partition": partition,
        "result": "fail",
        "retry_attempt": 1,
        "subtest": None,
        "unit": unit,
        "variant": variant,
    }


@dataclass
class _Attempt:
    failures: list[dict] = field(default_factory=list)
    running: bool = False
    no_tests: bool = False
    finished_ms: int | None = None
    summary: dict | None = None
    summary_line: int | None = None


def parse_exunit_log(text: bytes | str, variant: str, partition: int | None = None, tree: dict | None = None) -> ExUnitLog:
    """Parse one job log. `tree` (the §5.3 index of the repository) is only
    used to find the test file of a `setup_all` failure."""
    attempts = [_Attempt()]
    block: dict | None = None  # failure whose block is open
    block_header = 0  # line number of its header
    needs_unit = False
    retry_start = None  # ticks of the retry line
    retry_ms = None
    selected_none = False

    for number, stamp, line in _lines(text):
        current = attempts[-1]
        if _RETRY_START in line and len(attempts) == 1:
            attempts.append(_Attempt())
            retry_start = timestamp_ticks(stamp) if stamp else None
            block = None
            continue
        if len(attempts) == 2 and any(marker in line for marker in _RETRY_END):
            if _RETRY_SELECTED_NONE in line:
                selected_none = True
            if retry_ms is None and retry_start is not None and stamp:
                end = timestamp_ticks(stamp)
                if end is not None:
                    retry_ms = (end - retry_start + 5_000) // 10_000
            block = None
            continue
        if _RUNNING in line:
            current.running = True
            block = None
            continue
        if _NO_TESTS in line:
            current.no_tests = True
            block = None
            continue

        m = _TEST_FAILURE.match(line)
        if m:
            block = _record(f"{m.group(3)} {m.group(2)}", "?", number, variant, partition)
            block_header, needs_unit = number, True
            current.failures.append(block)
            continue
        m = _MODULE_FAILURE.match(line)
        if m:
            module = m.group(2)
            block = _record(f"{module} setup_all", module_test_file(module, tree), number, variant, partition)
            block_header, needs_unit = number, False
            current.failures.append(block)
            continue

        m = _FINISHED.match(line)
        if m:
            if current.finished_ms is None and current.summary is None:
                current.finished_ms = seconds_to_ms(m.group(1))
            block = None
            continue
        m = _SUMMARY.match(line)
        if m:
            if current.summary is None:
                current.summary = {
                    "doctests": int(m.group(1) or 0),
                    "excluded": int(m.group(4) or 0),
                    "failures": int(m.group(3)),
                    "finished_ms": current.finished_ms,
                    "tests": int(m.group(2)),
                }
                current.summary_line = number
            block = None
            continue

        if block is None:
            continue
        if number == block_header + 1:
            m = _PARAMETERS.match(line)
            if m:
                block["subtest"] = m.group(1)
                continue
        if needs_unit:
            m = _LOCATION.match(line)
            if m:
                block["unit"] = m.group(1)
                needs_unit = False

    first = attempts[0]
    log = ExUnitLog(summary=first.summary, summary_line=first.summary_line, retry_ms=retry_ms)
    log.results.extend(first.failures)
    log.no_test_results = first.summary is None and (first.no_tests or not first.running)
    log.truncated = first.summary is None and first.running and not first.no_tests

    if len(attempts) == 2:
        log.retried = True
        second = attempts[1]
        if second.no_tests or selected_none:
            log.retry_inconclusive = True
        else:
            again = set()
            for record in second.failures:
                record["retry_attempt"] = 2
                again.add((record["unit"], record["name"], record["subtest"]))
                log.results.append(record)
            if second.summary is None:
                log.truncated = True
            else:
                seen = set()
                for record in first.failures:
                    key = (record["unit"], record["name"], record["subtest"])
                    if key in again or key in seen:
                        continue
                    seen.add(key)
                    log.results.append(
                        dict(record, inferred=True, log_line=second.summary_line, result="pass", retry_attempt=2)
                    )
    return log

