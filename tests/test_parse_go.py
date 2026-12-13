"""Parser of `go test -v` logs (CONTRACT §8.1, §8.3) and its golden files."""

import io
import json
import lzma
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba.freeze import reduce_log
from criba.parse_go import parse_go_log, seconds_to_ms, unit_of

MODULE = "github.com/supabase/auth"
TS = "2026-11-16T14:16:06.0604407Z "
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "go"
GOLDEN_FIELDS = ("name", "subtest", "variant", "result", "duration_ms", "unit")


def _log(*lines: str, bom: bool = True) -> bytes:
    text = "".join(TS + line + "\n" for line in lines)
    return (("﻿" if bom else "") + text).encode()


def _brief(log):
    return [(r["unit"], r["name"], r["subtest"], r["result"], r["duration_ms"]) for r in log.results]


class ParseGoTest(unittest.TestCase):
    def test_nested_subtests(self):
        text = _log(
            "=== RUN   TestWatchNotify",
            "=== RUN   TestWatchNotify/EndToEnd",
            "=== RUN   TestWatchNotify/EndToEnd/Deep",
            "        --- PASS: TestWatchNotify/EndToEnd/Deep (0.01s)",
            "    --- FAIL: TestWatchNotify/EndToEnd (0.04s)",
            "--- FAIL: TestWatchNotify (10.04s)",
            "FAIL",
            "FAIL\tgithub.com/supabase/auth/internal/reloader\t11.778s",
        )
        log = parse_go_log(text, "orioledb", MODULE)
        self.assertEqual(
            _brief(log),
            [
                ("internal/reloader", "TestWatchNotify/EndToEnd/Deep", "EndToEnd/Deep", "pass", 10),
                ("internal/reloader", "TestWatchNotify/EndToEnd", "EndToEnd", "fail", 40),
                ("internal/reloader", "TestWatchNotify", None, "fail", 10040),
            ],
        )
        self.assertEqual([r["log_line"] for r in log.results], [4, 5, 6])
        self.assertEqual(log.packages, [{"duration_ms": 11778, "log_line": 8, "result": "fail", "unit": "internal/reloader"}])
        self.assertEqual(log.top_level_failures, 1)
        self.assertEqual(log.flags, [])

    def test_record_fields(self):
        text = _log("--- PASS: TestParse (0.00s)", "PASS", "ok  \tgithub.com/supabase/auth/internal/conf\t0.512s")
        log = parse_go_log(text, "postgres", MODULE, partition=3)
        self.assertEqual(
            log.results,
            [
                {
                    "duration_ms": 0,
                    "inferred": False,
                    "log_line": 1,
                    "name": "TestParse",
                    "partition": 3,
                    "result": "pass",
                    "retry_attempt": 1,
                    "subtest": None,
                    "unit": "internal/conf",
                    "variant": "postgres",
                }
            ],
        )

    def test_masked_result_line(self):
        # Real line of job 133354826021: GitHub masked the end of the line as a secret.
        text = _log(
            "--- PASS: TestExtractBearerTokenCaseInsensitive (0.00s)",
            "    --- PASS: TestExtractBearerTokenCaseInsensitive/***",
            "    --- PASS: TestExtractBearerTokenCaseInsensitive/bearer (0.00s)",
            "PASS",
            "ok  \tgithub.com/supabase/auth/internal/api\t1.000s",
        )
        log = parse_go_log(text, "orioledb", MODULE)
        self.assertEqual(
            _brief(log),
            [
                ("internal/api", "TestExtractBearerTokenCaseInsensitive", None, "pass", 0),
                ("internal/api", "TestExtractBearerTokenCaseInsensitive/***", "***", "pass", None),
                ("internal/api", "TestExtractBearerTokenCaseInsensitive/bearer", "bearer", "pass", 0),
            ],
        )

    def test_skip(self):
        text = _log(
            "=== RUN   TestIndexWorker/TestConcurrentWorkers",
            "    indexworker_test.go:40: skipping on OrioleDB",
            "    --- SKIP: TestIndexWorker/TestConcurrentWorkers (0.02s)",
            "--- PASS: TestIndexWorker (0.30s)",
            "PASS",
            "ok  \tgithub.com/supabase/auth/internal/indexworker\t1.204s",
        )
        log = parse_go_log(text, "orioledb", MODULE)
        self.assertEqual([r["result"] for r in log.results], ["skip", "pass"])
        self.assertEqual(log.results[0]["subtest"], "TestConcurrentWorkers")

    def test_packages_in_series_and_root_unit(self):
        text = _log(
            "--- PASS: TestRoot (0.10s)",
            "ok  \tgithub.com/supabase/auth\t1.000s",
            "--- FAIL: TestA (0.20s)",
            "FAIL\tgithub.com/supabase/auth/internal/a\t2.000s",
            "--- PASS: TestB (0.30s)",
            "ok  \tgithub.com/supabase/auth/internal/b\t3.000s\tcoverage: 50.0% of statements",
        )
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual([(r["name"], r["unit"]) for r in log.results], [("TestRoot", "."), ("TestA", "internal/a"), ("TestB", "internal/b")])
        self.assertEqual([(p["unit"], p["result"], p["duration_ms"]) for p in log.packages], [(".", "ok", 1000), ("internal/a", "fail", 2000), ("internal/b", "ok", 3000)])

    def test_no_test_files(self):
        text = _log(
            "?   \tgithub.com/supabase/auth/cmd\t[no test files]",
            "--- PASS: TestX (0.01s)",
            "?   \tgithub.com/supabase/auth/docs\t[no test files]",
            "ok  \tgithub.com/supabase/auth/internal/x\t1.000s",
        )
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual(log.no_test_files, ["cmd", "docs"])
        self.assertEqual([(r["name"], r["unit"]) for r in log.results], [("TestX", "internal/x")])
        self.assertEqual([p["unit"] for p in log.packages], ["internal/x"])

    def test_only_no_test_files_is_no_test_results(self):
        log = parse_go_log(_log("?   \tgithub.com/supabase/auth/cmd\t[no test files]"), "postgres", MODULE)
        self.assertEqual(log.results, [])
        self.assertEqual(log.flags, ["no_test_results"])

    def test_truncated_log_without_package_line(self):
        text = _log(
            "--- PASS: TestA (0.01s)",
            "ok  \tgithub.com/supabase/auth/internal/a\t1.000s",
            "=== RUN   TestB",
            "--- PASS: TestB (0.02s)",
            "    --- FAIL: TestC/sub (0.03s)",
        )
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual([r["name"] for r in log.results], ["TestA"])
        self.assertTrue(log.truncated)
        self.assertEqual(log.flags, ["truncated"])

    def test_no_results_at_all(self):
        text = _log(
            "##[group]Run set -x",
            "\x1b[36;1mmake -j\"$MAKE_JOBS\" release-test\x1b[0m",
            "tools/bin/staticcheck ./...",
            "##[error]Process completed with exit code 2.",
        )
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual(log.results, [])
        self.assertFalse(log.truncated)
        self.assertEqual(log.flags, ["no_test_results"])

    def test_interleaved_linter_output(self):
        text = _log(
            "=== RUN   TestA",
            "go vet ./...",
            "internal/x/y.go:10:2: SA1019: foo is deprecated (staticcheck)",
            "--- PASS: TestA (0.01s)",
            "make[1]: Entering directory '/home/runner/_work/auth/auth/tools'",
            "ok, moving on 3s",
            "FAIL",
            "--- FAIL: TestB (0.02s)",
            "go: downloading golang.org/x/tools v0.51.0",
            "FAIL\tgithub.com/supabase/auth/internal/a\t1.500s",
        )
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual(_brief(log), [("internal/a", "TestA", None, "pass", 10), ("internal/a", "TestB", None, "fail", 20)])
        self.assertEqual([r["log_line"] for r in log.results], [4, 8])

    def test_ansi_crlf_and_no_timestamp(self):
        text = (
            "﻿\x1b[32m--- PASS: TestA (0.01s)\x1b[0m\r\n"
            "ok  \tgithub.com/supabase/auth/internal/a\t1.000s\r\n"
        ).encode()
        log = parse_go_log(text, "postgres", MODULE)
        self.assertEqual(_brief(log), [("internal/a", "TestA", None, "pass", 10)])

    def test_str_input_and_invalid_utf8(self):
        raw = _log("    t.go:1: \xff", "--- PASS: TestA (0.01s)", "ok  \tgithub.com/supabase/auth/a\t1.000s").replace("\xff".encode(), b"\xff")
        self.assertEqual(_brief(parse_go_log(raw, "postgres", MODULE)), [("a", "TestA", None, "pass", 10)])
        self.assertEqual(_brief(parse_go_log(raw.decode("utf-8", errors="replace"), "postgres", MODULE)), [("a", "TestA", None, "pass", 10)])

    def test_mass_failure(self):
        lines = []
        for i in range(21):
            lines.append(f"    --- FAIL: TestDB{i}/sub (0.01s)")
            lines.append(f"--- FAIL: TestDB{i} (0.01s)")
        lines.append("FAIL\tgithub.com/supabase/auth/internal/models\t5.000s")
        log = parse_go_log(_log(*lines), "postgres", MODULE)
        self.assertEqual(log.top_level_failures, 21)
        self.assertTrue(log.mass_failure)
        self.assertEqual(log.flags, ["mass_failure"])

    def test_twenty_failures_is_not_mass_failure(self):
        lines = [f"--- FAIL: TestDB{i} (0.01s)" for i in range(20)]
        lines += [f"    --- FAIL: TestDB0/sub{i} (0.01s)" for i in range(10)]
        lines.append("FAIL\tgithub.com/supabase/auth/internal/models\t5.000s")
        log = parse_go_log(_log(*lines), "postgres", MODULE)
        self.assertEqual(log.top_level_failures, 20)
        self.assertFalse(log.mass_failure)

    def test_helpers(self):
        self.assertEqual(seconds_to_ms("10.04"), 10040)
        self.assertEqual(seconds_to_ms("0.0005"), 1)
        self.assertEqual(seconds_to_ms("11.778"), 11778)
        self.assertEqual(unit_of(MODULE, MODULE), ".")
        self.assertEqual(unit_of(MODULE + "/internal/api", MODULE), "internal/api")
        self.assertEqual(unit_of("github.com/supabase/authz/x", MODULE), "github.com/supabase/authz/x")


class ParseLogCommandTest(unittest.TestCase):
    def test_xz_log_to_jsonl(self):
        text = _log("--- PASS: TestA (0.01s)", "ok  \tgithub.com/supabase/auth/internal/a\t1.000s")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "1.log.xz"
            path.write_bytes(lzma.compress(text, format=lzma.FORMAT_XZ))
            out, err = io.StringIO(), io.StringIO()
            code = cli.main(["parse-log", "--lang", "go", "--variant", "OrioleDB", str(path)], stdout=out, stderr=err)
        self.assertEqual(code, 0, err.getvalue())
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["variant"], "orioledb")
        self.assertEqual(record["unit"], "internal/a")
        self.assertEqual(lines[0], json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":")))

    def test_missing_file(self):
        err = io.StringIO()
        code = cli.main(["parse-log", "--lang", "go", "--variant", "postgres", "/nonexistent/x.log"], stdout=io.StringIO(), stderr=err)
        self.assertEqual(code, 1)


class GoldenTest(unittest.TestCase):
    """The parser against the golden files of real logs (C3)."""

    def setUp(self):
        self.jobs = json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))

    def _text(self, job_id):
        return lzma.decompress((FIXTURES / f"{job_id}.log.xz").read_bytes())

    def _golden(self, job_id):
        lines = (FIXTURES / f"{job_id}.golden.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def test_four_real_jobs(self):
        self.assertEqual(sorted(self.jobs), ["125959204220", "133354826021", "138410421703", "138410422301"])

    def test_matches_golden(self):
        for job_id, meta in sorted(self.jobs.items()):
            with self.subTest(job=job_id):
                log = parse_go_log(self._text(job_id), meta["variant"], MODULE, meta["partition"])
                got = [{f: r[f] for f in GOLDEN_FIELDS} for r in log.results]
                want = [{f: r[f] for f in GOLDEN_FIELDS} for r in self._golden(job_id)]
                self.assertEqual(len(got), len(want))
                for i, (g, w) in enumerate(zip(got, want)):
                    self.assertEqual(g, w, f"record {i + 1}")

    def test_job_info(self):
        logs = {job_id: parse_go_log(self._text(job_id), m["variant"], MODULE) for job_id, m in self.jobs.items()}
        self.assertEqual(logs["138410422301"].flags, ["no_test_results"])
        for job_id in ("125959204220", "133354826021", "138410421703"):
            self.assertEqual(logs[job_id].flags, [], job_id)
            self.assertTrue(logs[job_id].packages, job_id)
        self.assertEqual(logs["133354826021"].top_level_failures, 1)
        self.assertEqual(logs["125959204220"].top_level_failures, 1)
        self.assertEqual(logs["138410421703"].top_level_failures, 0)
        reloader = [p for p in logs["133354826021"].packages if p["unit"] == "internal/reloader"]
        self.assertEqual(reloader, [{"duration_ms": 11778, "log_line": reloader[0]["log_line"], "result": "fail", "unit": "internal/reloader"}])

    def test_reduced_log_gives_same_records(self):
        # CONTRACT §5.4: same result on the full and the frozen log (line numbers aside).
        for job_id, meta in sorted(self.jobs.items()):
            with self.subTest(job=job_id):
                text = self._text(job_id)
                full = parse_go_log(text, meta["variant"], MODULE)
                slim = parse_go_log(reduce_log(text), meta["variant"], MODULE)
                strip = lambda rs: [{k: v for k, v in r.items() if k != "log_line"} for r in rs]
                self.assertEqual(strip(slim.results), strip(full.results))
                self.assertEqual(slim.flags, full.flags)
                self.assertEqual(
                    [(p["unit"], p["result"], p["duration_ms"]) for p in slim.packages],
                    [(p["unit"], p["result"], p["duration_ms"]) for p in full.packages],
                )


class VerifyIndependenceTest(unittest.TestCase):
    def test_compare_golden_does_not_import_criba(self):
        source = (FIXTURES.parent.parent / "verify" / "compare_golden.py").read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            self.assertFalse(stripped.startswith(("import criba", "from criba")), line)


if __name__ == "__main__":
    unittest.main()
