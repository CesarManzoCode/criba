"""Parser of ExUnit logs (CONTRACT §8.2, §8.3) and its golden files."""

import io
import json
import lzma
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba.freeze import reduce_log
from criba.parse_exunit import module_test_file, parse_exunit_log, timestamp_ticks, underscore

TS = "2026-11-20T00:28:04.4937362Z "
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "exunit"
GOLDEN_FIELDS = ("name", "subtest", "variant", "partition", "result", "retry_attempt", "inferred", "unit")
DOTS = "\x1b[32m.\x1b[0m" * 12
EXCLUDING = "Excluding tags: [:failing, :requires_orioledb]"
PRESENCE = "Realtime.PresenceTest test leave is observed"


def _log(*lines) -> bytes:
    """Each line is a string (default timestamp) or `(timestamp, string)`."""
    out = []
    for line in lines:
        stamp, content = (line if isinstance(line, tuple) else (TS.strip(), line))
        out.append(f"{stamp} {content}\n")
    return ("﻿" + "".join(out)).encode()


def _brief(log):
    return [(r["result"], r["retry_attempt"], r["inferred"], r["name"], r["subtest"], r["unit"]) for r in log.results]


def _failure(n=1, title="test leave is observed", module="Realtime.PresenceTest", path="test/realtime/presence_test.exs:434", params=None):
    lines = ["", f"  {n}) {title} ({module})"]
    if params is not None:
        lines.append(f"     Parameters: {params}")
    lines += [
        f"     \x1b[1m\x1b[30m{path}\x1b[0m",
        "     \x1b[31mAssertion failed, no matching message after 100ms\x1b[0m",
        "     \x1b[36mstacktrace:\x1b[0m",
        f"       {path.rsplit(':', 1)[0]}:442: (test)",
        "",
        "     The following output was logged:",
        "     00:31:48.626 error_code=DatabaseIpVersionIsIpv4 [warning] resolved to an IPv4 address",
        "     Parameters: %{logged: true}",
        "     test/realtime/other_test.exs:12",
        "     ",
    ]
    return lines


def _attempt1(*failures, summary="\x1b[31m1 doctest, 642 tests, 1 failure (17 excluded)\x1b[0m"):
    lines = ["Running ExUnit with seed: 417980, max_cases: 4", EXCLUDING, "", DOTS]
    for block in failures:
        lines += block
    lines += [DOTS, "Finished in 220.9 seconds (26.9s async, 194.0s sync)", summary]
    return lines


class ParseExUnitTest(unittest.TestCase):
    def test_failure_without_parameters(self):
        log = parse_exunit_log(_log(*_attempt1(_failure())), "pg15", 1)
        self.assertEqual(_brief(log), [("fail", 1, False, PRESENCE, None, "test/realtime/presence_test.exs")])
        self.assertEqual(
            log.results[0],
            {
                "duration_ms": None,
                "inferred": False,
                "log_line": 6,
                "name": PRESENCE,
                "partition": 1,
                "result": "fail",
                "retry_attempt": 1,
                "subtest": None,
                "unit": "test/realtime/presence_test.exs",
                "variant": "pg15",
            },
        )
        self.assertEqual(log.flags, [])
        self.assertIsNone(log.retry_ms)
        self.assertFalse(log.retried)

    def test_failure_with_parameters(self):
        block = _failure(
            title="test database error handles small pool size",
            module="Realtime.Tenants.AuthorizationTest",
            path="test/realtime/tenants/authorization_test.exs:420",
            params="%{authorize_function: false}",
        )
        log = parse_exunit_log(_log(*_attempt1(block)), "pg17", 4)
        self.assertEqual(
            _brief(log),
            [
                (
                    "fail",
                    1,
                    False,
                    "Realtime.Tenants.AuthorizationTest test database error handles small pool size",
                    "%{authorize_function: false}",
                    "test/realtime/tenants/authorization_test.exs",
                )
            ],
        )

    def test_logged_output_is_not_read(self):
        # The logged `Parameters:` and `test/...exs:N` lines after the real ones change nothing.
        block = _failure(path="test/realtime/presence_test.exs:434")
        log = parse_exunit_log(_log(*_attempt1(block)), "pg15", 1)
        self.assertEqual(log.results[0]["subtest"], None)
        self.assertEqual(log.results[0]["unit"], "test/realtime/presence_test.exs")

    def test_failure_without_location(self):
        text = _log(*_attempt1(["", "  1) test odd (Realtime.OddTest)", "     ** (exit) killed", ""]))
        self.assertEqual(parse_exunit_log(text, "pg15", 1).results[0]["unit"], "?")

    def test_setup_all_failure(self):
        block = [
            "",
            "  1) Realtime.Tenants.JanitorTest: failure on setup_all callback, all tests have been invalidated",
            "     ** (MatchError) no match of right hand side value: {:error, :timeout}",
            "     stacktrace:",
            "       test/realtime/tenants/janitor_test.exs:12: Realtime.Tenants.JanitorTest.__ex_unit_setup_all_0/1",
            "",
        ]
        text = _log(*_attempt1(block, summary="\x1b[31m4 tests, 4 failures\x1b[0m"))
        log = parse_exunit_log(text, "pg15", 2)
        self.assertEqual(_brief(log), [("fail", 1, False, "Realtime.Tenants.JanitorTest setup_all", None, "?")])
        tree = {"files": ["lib/realtime/tenants/janitor.ex", "test/realtime/tenants/janitor_test.exs"], "ex_refs": {}}
        self.assertEqual(parse_exunit_log(text, "pg15", 2, tree).results[0]["unit"], "test/realtime/tenants/janitor_test.exs")

    def test_module_test_file(self):
        self.assertEqual(module_test_file("Realtime.FooTest", None), "?")
        tree = {
            "files": ["test/realtime/foo_test.exs", "test/misc/odd_name_test.exs", "test/misc/other_test.exs"],
            "ex_refs": {
                "test/misc/odd_name_test.exs": ["Realtime.OddTest", "Realtime.Repo"],
                "test/misc/other_test.exs": ["Realtime.Repo"],
            },
        }
        self.assertEqual(module_test_file("Realtime.FooTest", tree), "test/realtime/foo_test.exs")
        self.assertEqual(module_test_file("Realtime.OddTest", tree), "test/misc/odd_name_test.exs")
        self.assertEqual(module_test_file("Realtime.Repo", tree), "?")
        self.assertEqual(module_test_file("Realtime.MissingTest", tree), "?")

    def test_retry_passes(self):
        lines = _attempt1(_failure(), summary="\x1b[31m1 doctest, 651 tests, 1 failure (35 excluded)\x1b[0m")
        lines += [
            "[os_mon] memory supervisor port (memsup): Erlang has closed",
            ("2026-11-20T00:31:46.7541773Z", "##[warning]Tests failed, retrying only the failed tests once"),
            "03:35:37.418 [info] Migrations already up",
            "Running ExUnit with seed: 861530, max_cases: 4",
            EXCLUDING,
            "",
            "\x1b[32m.\x1b[0m",
            "Finished in 3.4 seconds (0.3s async, 3.1s sync)",
            "\x1b[32m1 test, 0 failures\x1b[0m",
            ("2026-11-20T00:31:50.4061907Z", "Retry passed - the original failure was a flake, reporting it"),
        ]
        text = _log(*lines)
        log = parse_exunit_log(text, "orioledb17", 4)
        unit = "test/realtime/presence_test.exs"
        self.assertEqual(_brief(log), [("fail", 1, False, PRESENCE, None, unit), ("pass", 2, True, PRESENCE, None, unit)])
        summary2 = len(lines) - 1  # 1-based line of `1 test, 0 failures`
        self.assertEqual(log.results[1]["log_line"], summary2)
        self.assertEqual(log.results[1]["duration_ms"], None)
        self.assertEqual(log.retry_ms, 3652)
        self.assertTrue(log.retried)
        self.assertEqual(log.flags, [])
        self.assertEqual(log.summary, {"doctests": 1, "excluded": 35, "failures": 1, "finished_ms": 220900, "tests": 651})

    def test_retry_fails(self):
        lines = _attempt1(_failure())
        lines += [
            ("2026-11-20T00:31:46.7541773Z", "##[warning]Tests failed, retrying only the failed tests once"),
            "Running ExUnit with seed: 244948, max_cases: 4",
            EXCLUDING,
            *_failure(),
            "Finished in 0.4 seconds (0.00s async, 0.4s sync)",
            "\x1b[31m1 test, 1 failure\x1b[0m",
            ("2026-11-20T00:31:50.4061907Z", "##[error]Retry also failed with exit code 2 - genuine failure"),
            "##[error]Process completed with exit code 2.",
        ]
        log = parse_exunit_log(_log(*lines), "pg15", 1)
        unit = "test/realtime/presence_test.exs"
        self.assertEqual(_brief(log), [("fail", 1, False, PRESENCE, None, unit), ("fail", 2, False, PRESENCE, None, unit)])
        self.assertEqual(log.retry_ms, 3652)
        self.assertEqual(log.flags, [])
        self.assertEqual(log.summary["failures"], 1)

    def test_retry_partly_passes(self):
        other = _failure(n=2, title="test join works", module="Realtime.JoinTest", path="test/realtime/join_test.exs:9")
        lines = _attempt1(_failure(), other, summary="2 tests, 2 failures")
        lines += [
            "##[warning]Tests failed, retrying only the failed tests once",
            "Running ExUnit with seed: 1, max_cases: 4",
            *_failure(),
            "Finished in 0.4 seconds",
            "2 tests, 1 failure",
            "##[error]Retry also failed with exit code 2 - genuine failure",
        ]
        log = parse_exunit_log(_log(*lines), "pg15", 1)
        self.assertEqual(
            [(r["result"], r["retry_attempt"], r["inferred"], r["name"]) for r in log.results],
            [
                ("fail", 1, False, PRESENCE),
                ("fail", 1, False, "Realtime.JoinTest test join works"),
                ("fail", 2, False, PRESENCE),
                ("pass", 2, True, "Realtime.JoinTest test join works"),
            ],
        )
        self.assertEqual(log.results[3]["unit"], "test/realtime/join_test.exs")

    def test_retry_inconclusive(self):
        block = _failure(params="%{authorize_function: false}")
        lines = _attempt1(block)
        lines += [
            ("2026-11-27T10:59:14.4803916Z", "##[warning]Tests failed, retrying only the failed tests once"),
            "[test_helper.exs] Time to start tests: 84 ms",
            "There are no tests to run",
            ("2026-11-27T10:59:17.7116059Z", "##[error]Retry selected no tests to re-run (see script comment for why) - treating as a genuine failure"),
        ]
        log = parse_exunit_log(_log(*lines), "pg17", 4)
        self.assertEqual([(r["result"], r["retry_attempt"]) for r in log.results], [("fail", 1)])
        self.assertTrue(log.retry_inconclusive)
        self.assertEqual(log.flags, ["retry_inconclusive"])
        self.assertEqual(log.retry_ms, 3231)

    def test_summary_with_doctests(self):
        text = _log(
            "Running ExUnit with seed: 972183, max_cases: 4",
            DOTS,
            "Finished in 145.4 seconds (71.3s async, 74.1s sync)",
            "\x1b[32m18 doctests, 916 tests, 0 failures (1 excluded)\x1b[0m",
        )
        log = parse_exunit_log(text, "orioledb17", 3)
        self.assertEqual(log.results, [])
        self.assertEqual(log.summary, {"doctests": 18, "excluded": 1, "failures": 0, "finished_ms": 145400, "tests": 916})
        self.assertEqual(log.summary_line, 4)
        self.assertEqual(log.flags, [])

    def test_summary_without_doctests(self):
        text = _log("Running ExUnit with seed: 1, max_cases: 4", DOTS, "Finished in 0.4 seconds (0.00s async, 0.4s sync)", "1 test, 0 failures")
        log = parse_exunit_log(text, "pg15", 1)
        self.assertEqual(log.summary, {"doctests": 0, "excluded": 0, "failures": 0, "finished_ms": 400, "tests": 1})

    def test_summary_of_attempt_1_only(self):
        lines = _attempt1(_failure(), summary="1 doctest, 10 tests, 1 failure (2 excluded)")
        lines += ["retrying only the failed tests once", "Running ExUnit", "Finished in 1.0 seconds", "1 test, 0 failures", "Retry passed"]
        log = parse_exunit_log(_log(*lines), "pg15", 1)
        self.assertEqual(log.summary, {"doctests": 1, "excluded": 2, "failures": 1, "finished_ms": 220900, "tests": 10})
        self.assertEqual(log.retry_ms, 0)  # both lines carry the same timestamp
        self.assertTrue(log.retried)

    def test_mass_failure(self):
        log = parse_exunit_log(_log("Running ExUnit", "Finished in 9.0 seconds", "830 tests, 21 failures"), "pg15", 1)
        self.assertTrue(log.mass_failure)
        self.assertEqual(log.flags, ["mass_failure"])
        log = parse_exunit_log(_log("Running ExUnit", "Finished in 9.0 seconds", "830 tests, 20 failures"), "pg15", 1)
        self.assertFalse(log.mass_failure)

    def test_no_test_results(self):
        text = _log("##[group]Run mix test", "** (CompileError) lib/realtime.ex:1: undefined function", "##[error]Process completed with exit code 1.")
        log = parse_exunit_log(text, "pg15", 1)
        self.assertEqual(log.results, [])
        self.assertIsNone(log.summary)
        self.assertEqual(log.flags, ["no_test_results"])
        log = parse_exunit_log(_log("Running ExUnit", "There are no tests to run"), "pg15", 1)
        self.assertEqual(log.flags, ["no_test_results"])

    def test_truncated(self):
        log = parse_exunit_log(_log("Running ExUnit with seed: 1, max_cases: 4", *_failure(), DOTS), "pg15", 1)
        self.assertEqual(len(log.results), 1)
        self.assertIsNone(log.summary)
        self.assertEqual(log.flags, ["truncated"])

    def test_crlf_and_no_timestamp(self):
        text = (
            "﻿Running ExUnit\r\n"
            "  1) test a (A.Test)\r\n"
            "     \x1b[1mtest/a_test.exs:3\x1b[0m\r\n"
            "Finished in 1.0 seconds\r\n"
            "1 test, 1 failure\r\n"
        ).encode()
        log = parse_exunit_log(text, "pg15", 1)
        self.assertEqual(_brief(log), [("fail", 1, False, "A.Test test a", None, "test/a_test.exs")])

    def test_helpers(self):
        self.assertEqual(underscore("Realtime.GenRpcPubSubTest"), "realtime/gen_rpc_pub_sub_test")
        self.assertEqual(underscore("Realtime.API.HTTPClientTest"), "realtime/api/http_client_test")
        self.assertEqual(timestamp_ticks("1970-01-01T00:00:01.5Z"), 15_000_000)
        self.assertEqual(timestamp_ticks("1970-01-01T00:00:01Z"), 10_000_000)
        self.assertIsNone(timestamp_ticks("not-a-time"))


class ParseLogCommandTest(unittest.TestCase):
    def test_exunit_xz_log_to_jsonl(self):
        text = _log(*_attempt1(_failure()))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "1.log.xz"
            path.write_bytes(lzma.compress(text, format=lzma.FORMAT_XZ))
            out, err = io.StringIO(), io.StringIO()
            code = cli.main(["parse-log", "--lang", "exunit", "--variant", "PG15", "--partition", "2", str(path)], stdout=out, stderr=err)
        self.assertEqual(code, 0, err.getvalue())
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual((record["variant"], record["partition"], record["unit"]), ("pg15", 2, "test/realtime/presence_test.exs"))
        self.assertEqual(lines[0], json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


class GoldenTest(unittest.TestCase):
    """The parser against the golden files of real logs (C4)."""

    def setUp(self):
        self.jobs = json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))

    def _text(self, job_id):
        return lzma.decompress((FIXTURES / f"{job_id}.log.xz").read_bytes())

    def _golden(self, job_id):
        lines = (FIXTURES / f"{job_id}.golden.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def test_four_real_jobs(self):
        self.assertEqual(sorted(self.jobs), ["135988439684", "140462596528", "141613741501", "141613741734"])

    def test_matches_golden(self):
        for job_id, meta in sorted(self.jobs.items()):
            with self.subTest(job=job_id):
                log = parse_exunit_log(self._text(job_id), meta["variant"], meta["partition"])
                got = [{f: r[f] for f in GOLDEN_FIELDS} for r in log.results]
                want = [{f: r[f] for f in GOLDEN_FIELDS} for r in self._golden(job_id)]
                self.assertEqual(len(got), len(want))
                for i, (g, w) in enumerate(zip(got, want)):
                    self.assertEqual(g, w, f"record {i + 1}")

    def test_job_info(self):
        logs = {job_id: parse_exunit_log(self._text(job_id), m["variant"], m["partition"]) for job_id, m in self.jobs.items()}
        self.assertEqual(logs["141613741501"].summary, {"doctests": 1, "excluded": 35, "failures": 1, "finished_ms": 168800, "tests": 651})
        self.assertEqual(logs["135988439684"].summary, {"doctests": 1, "excluded": 17, "failures": 1, "finished_ms": 220900, "tests": 642})
        self.assertEqual(logs["140462596528"].summary, {"doctests": 4, "excluded": 8, "failures": 1, "finished_ms": 134800, "tests": 824})
        self.assertEqual(logs["141613741734"].summary, {"doctests": 18, "excluded": 1, "failures": 0, "finished_ms": 145400, "tests": 916})
        self.assertEqual(logs["140462596528"].flags, ["retry_inconclusive"])
        for job_id in ("141613741501", "135988439684", "141613741734"):
            self.assertEqual(logs[job_id].flags, [], job_id)
        for job_id in ("141613741501", "135988439684", "140462596528"):
            self.assertTrue(logs[job_id].retried, job_id)
            self.assertGreater(logs[job_id].retry_ms, 0, job_id)
        self.assertFalse(logs["141613741734"].retried)
        self.assertIsNone(logs["141613741734"].retry_ms)

    def test_reduced_log_gives_same_records(self):
        # CONTRACT §5.4: same result on the full and the frozen log (line numbers aside).
        for job_id, meta in sorted(self.jobs.items()):
            with self.subTest(job=job_id):
                text = self._text(job_id)
                full = parse_exunit_log(text, meta["variant"], meta["partition"])
                slim = parse_exunit_log(reduce_log(text), meta["variant"], meta["partition"])
                strip = lambda rs: [{k: v for k, v in r.items() if k != "log_line"} for r in rs]
                self.assertEqual(strip(slim.results), strip(full.results))
                self.assertEqual(slim.flags, full.flags)
                self.assertEqual(slim.summary, full.summary)
                self.assertEqual(slim.retry_ms, full.retry_ms)


if __name__ == "__main__":
    unittest.main()
