"""Cost of flakiness and `cost` subcommand (CONTRACT §14, C12)."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.cost import CostError, cost, split
from tests.test_detect import AUTH, MANIFEST_SHA, RT, SHA_A, job, result, write_model

ROOT = Path(__file__).resolve().parent.parent
UNIT_RT = "test/realtime/a_test.exs"


def with_(j: dict, **changes) -> dict:
    return dict(j, **changes)


def flaky_report(identities: list[tuple]) -> dict:
    flaky = []
    for repo, unit, name, subtest, variant in identities:
        flaky.append(
            {
                "commits": 1,
                "evidence": [],
                "fail_count": 1,
                "name": name,
                "pass_count": 1,
                "repo": repo,
                "subtest": subtest,
                "unit": unit,
                "variant": variant,
            }
        )
    return {
        "flaky": flaky,
        "format": "criba-flaky/1",
        "params": {"mass_failure_threshold": 20, "min_distinct_commits": 1},
        "snapshot_sha256": MANIFEST_SHA,
    }


class SplitTest(unittest.TestCase):
    def test_exact_split_with_remainder(self):
        self.assertEqual(split(10, 3), [4, 3, 3])
        self.assertEqual(split(2, 3), [1, 1, 0])
        self.assertEqual(split(9, 3), [3, 3, 3])
        self.assertEqual(split(7, 1), [7])
        for c in range(0, 50):
            for k in range(1, 7):
                parts = split(c, k)
                self.assertEqual(sum(parts), c)
                self.assertLessEqual(max(parts) - min(parts), 1)


class CostTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def model(self, jobs, results) -> Path:
        return write_model(self.tmp / "out" / "normalized", jobs, results)

    def test_retry_with_two_failures_one_flaky(self):
        j = with_(job(RT, 10, 1, 101, "pg15", SHA_A, partition=1), retry_ms=1001)
        results = [
            result(j, "M test a", "fail", 5, unit=UNIT_RT),
            result(j, "M test b", "fail", 9, unit=UNIT_RT),
            result(j, "M test a", "pass", 20, unit=UNIT_RT, retry_attempt=2, inferred=True),
            result(j, "M test b", "fail", 15, unit=UNIT_RT, retry_attempt=2),
        ]
        flaky_a = (RT, UNIT_RT, "M test a", None, "pg15")
        report = cost(self.model([j], results), flaky_report([flaky_a]))
        # 1001 ms between two identities: "M test a" sorts first and gets 501.
        self.assertEqual(
            report["per_test"],
            [{"attributed_ms": 501, "name": "M test a", "repo": RT, "reruns": 0, "retries": 1, "subtest": None, "unit": UNIT_RT, "variant": "pg15"}],
        )
        self.assertEqual(report["totals"], {"attributed_minutes": 0.01, "attributed_ms": 501, "reruns": 0, "retries": 1})

    def test_flaky_second_in_order_gets_the_smaller_share(self):
        j = with_(job(RT, 10, 1, 101, "pg15", SHA_A, partition=1), retry_ms=1001)
        results = [result(j, "M test a", "fail", 5, unit=UNIT_RT), result(j, "M test b", "fail", 9, unit=UNIT_RT)]
        report = cost(self.model([j], results), flaky_report([(RT, UNIT_RT, "M test b", None, "pg15")]))
        self.assertEqual(report["per_test"][0]["attributed_ms"], 500)

    def test_rerun_with_carried_over_jobs_that_do_not_count(self):
        a1_fail = with_(job(AUTH, 20, 1, 201, "postgres", SHA_A), duration_ms=4000)
        a1_ok = with_(job(AUTH, 20, 1, 202, "orioledb", SHA_A, flags=()), duration_ms=5000, conclusion="success")
        a2_rerun = with_(job(AUTH, 20, 2, 203, "postgres", SHA_A), duration_ms=7001, conclusion="success")
        a2_carried = with_(job(AUTH, 20, 2, 204, "orioledb", SHA_A, flags=("carried_over",)), duration_ms=5000)
        results = [
            result(a1_fail, "TestX", "fail", 3),
            result(a1_fail, "TestY", "fail", 4),
            result(a1_ok, "TestX", "pass", 3),
            result(a2_rerun, "TestX", "pass", 3),
            result(a2_rerun, "TestY", "pass", 4),
        ]
        flaky = [(AUTH, "internal/api", "TestX", None, "postgres"), (AUTH, "internal/api", "TestY", None, "postgres")]
        report = cost(self.model([a1_fail, a1_ok, a2_rerun, a2_carried], results), flaky_report(flaky))
        # Only the 7001 ms of the job that ran again count; TestX sorts first and gets the extra ms.
        self.assertEqual([(p["name"], p["reruns"], p["retries"], p["attributed_ms"]) for p in report["per_test"]], [("TestX", 1, 0, 3501), ("TestY", 1, 0, 3500)])
        self.assertEqual(report["totals"], {"attributed_minutes": 0.12, "attributed_ms": 7001, "reruns": 1, "retries": 0})

    def test_rerun_after_an_attempt_without_failures_is_not_a_rerun(self):
        a1 = with_(job(AUTH, 21, 1, 211, "postgres", SHA_A), conclusion="success")
        a2 = with_(job(AUTH, 21, 2, 212, "postgres", SHA_A), duration_ms=9000)
        a3 = with_(job(AUTH, 21, 3, 213, "postgres", SHA_A), duration_ms=6000)
        results = [result(a1, "TestX", "pass", 1), result(a2, "TestX", "fail", 1), result(a3, "TestX", "pass", 1)]
        report = cost(self.model([a1, a2, a3], results), flaky_report([(AUTH, "internal/api", "TestX", None, "postgres")]))
        # Attempt 2 follows a clean attempt 1; attempt 3 follows the failing attempt 2.
        self.assertEqual(report["totals"], {"attributed_minutes": 0.1, "attributed_ms": 6000, "reruns": 1, "retries": 0})

    def test_events_without_flaky_identities_do_not_count(self):
        j = with_(job(RT, 30, 1, 301, "pg17", SHA_A, partition=2), retry_ms=60000)
        empty_retry = with_(job(RT, 31, 1, 311, "pg17", SHA_A, partition=2), retry_ms=5000)
        results = [result(j, "M test z", "fail", 2, unit=UNIT_RT)]
        flaky = (RT, UNIT_RT, "M test q", None, "pg17")
        report = cost(self.model([j, empty_retry], results), flaky_report([flaky]))
        self.assertEqual(report["per_test"][0]["attributed_ms"], 0)
        self.assertEqual((report["per_test"][0]["retries"], report["per_test"][0]["reruns"]), (0, 0))
        self.assertEqual(report["totals"], {"attributed_minutes": 0.0, "attributed_ms": 0, "reruns": 0, "retries": 0})

    def test_retry_and_rerun_add_up(self):
        r1 = with_(job(RT, 40, 1, 401, "pg15", SHA_A, partition=1), retry_ms=90000, duration_ms=100000)
        r2 = with_(job(RT, 40, 2, 402, "pg15", SHA_A, partition=1), duration_ms=30000)
        results = [
            result(r1, "M test a", "fail", 2, unit=UNIT_RT),
            result(r1, "M test a", "fail", 8, unit=UNIT_RT, retry_attempt=2),
            result(r2, "M test a", "pass", 5, unit=UNIT_RT, inferred=True),
        ]
        report = cost(self.model([r1, r2], results), flaky_report([(RT, UNIT_RT, "M test a", None, "pg15")]))
        self.assertEqual((report["per_test"][0]["retries"], report["per_test"][0]["reruns"]), (1, 1))
        self.assertEqual(report["totals"], {"attributed_minutes": 2.0, "attributed_ms": 120000, "reruns": 1, "retries": 1})

    def test_header_and_snapshot_mismatch(self):
        directory = self.model([], [])
        report = cost(directory, flaky_report([]))
        self.assertEqual(
            report,
            {"format": "criba-cost/1", "per_test": [], "snapshot_sha256": MANIFEST_SHA, "totals": {"attributed_minutes": 0.0, "attributed_ms": 0, "reruns": 0, "retries": 0}},
        )
        other = dict(flaky_report([]), snapshot_sha256="0" * 64)
        with self.assertRaises(CostError):
            cost(directory, other)

    def test_cli_and_independent_recompute(self):
        a1 = with_(job(AUTH, 50, 1, 501, "postgres", SHA_A), duration_ms=4000)
        a2 = with_(job(AUTH, 50, 2, 502, "postgres", SHA_A), duration_ms=3333)
        r1 = with_(job(RT, 51, 1, 511, "pg15", SHA_A, partition=1), retry_ms=1000)
        results = [
            result(a1, "TestP", "fail", 1),
            result(a1, "TestQ", "fail", 2, subtest=None),
            result(a1, "TestQ/sub", "fail", 3, subtest="sub"),
            result(a2, "TestP", "pass", 1),
            result(r1, "M test a", "fail", 2, unit=UNIT_RT),
            result(r1, "M test b", "fail", 3, unit=UNIT_RT),
            result(r1, "M test c", "fail", 4, unit=UNIT_RT),
        ]
        self.model([a1, a2, r1], results)
        flaky = [(AUTH, "internal/api", "TestP", None, "postgres"), (AUTH, "internal/api", "TestQ/sub", "sub", "postgres"), (RT, UNIT_RT, "M test c", None, "pg15")]
        flaky_file = self.tmp / "flaky-report.json"
        snap.write_json(flaky_file, flaky_report(flaky))
        out_file = self.tmp / "cost-report.json"
        stdout, stderr = io.StringIO(), io.StringIO()
        code = cli.main(["cost", "--normalized", str(self.tmp / "out"), "--flaky", str(flaky_file), "--out", str(out_file)], stdout=stdout, stderr=stderr)
        self.assertEqual(code, 0, stderr.getvalue())
        data = out_file.read_bytes()
        self.assertEqual(data.decode("utf-8"), snap.dumps_json(json.loads(data)))
        self.assertNotIn(str(self.tmp).encode(), data)
        report = json.loads(data)
        # Rerun: 3333 among TestP, TestQ, TestQ/sub -> 1111 each. Retry: 1000 among a, b, c -> 334, 333, 333.
        self.assertEqual([p["attributed_ms"] for p in report["per_test"]], [1111, 1111, 333])
        self.assertEqual(json.loads(stdout.getvalue()), report["totals"])

        proc = subprocess.run(
            [sys.executable, str(ROOT / "verify" / "recompute_cost.py"), str(self.tmp / "out"), str(flaky_file), str(out_file)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        tampered = json.loads(data)
        tampered["per_test"][0]["attributed_ms"] += 1
        bad_file = self.tmp / "bad-cost.json"
        snap.write_json(bad_file, tampered)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "verify" / "recompute_cost.py"), str(self.tmp / "out"), str(flaky_file), str(bad_file)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 1, proc.stdout)

    def test_cli_bad_flaky_report_is_an_error(self):
        self.model([], [])
        stdout, stderr = io.StringIO(), io.StringIO()
        code = cli.main(["cost", "--normalized", str(self.tmp / "out"), "--flaky", str(self.tmp / "missing.json"), "--out", str(self.tmp / "c.json")], stdout=stdout, stderr=stderr)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
