"""Flakiness detector and `detect` subcommand (CONTRACT §9, §10, D7)."""

import io
import json
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.detect import detect

AUTH, RT = "supabase/auth", "supabase/realtime"
SHA_A, SHA_B = "a" * 40, "b" * 40
MANIFEST_SHA = "f" * 64


def job(repo, run_id, run_attempt, job_id, variant, tested_sha, partition=None, flags=()):
    return {
        "base_sha": None,
        "completed_at": "2026-11-03T14:10:00Z",
        "conclusion": "failure",
        "duration_ms": 1000,
        "flags": sorted(flags),
        "head_sha": tested_sha,
        "job_id": job_id,
        "name": f"job {job_id}",
        "partition": partition,
        "repo": repo,
        "retry_ms": None,
        "run_attempt": run_attempt,
        "run_id": run_id,
        "started_at": "2026-11-03T14:00:00Z",
        "summary": None,
        "tested_sha": tested_sha,
        "variant": variant,
    }


def result(j, name, outcome, log_line, *, unit="internal/api", subtest=None, retry_attempt=1, inferred=False):
    return {
        "duration_ms": None,
        "inferred": inferred,
        "job_id": j["job_id"],
        "log_line": log_line,
        "name": name,
        "partition": j["partition"],
        "repo": j["repo"],
        "result": outcome,
        "retry_attempt": retry_attempt,
        "run_attempt": j["run_attempt"],
        "run_id": j["run_id"],
        "subtest": subtest,
        "tested_sha": j["tested_sha"],
        "unit": unit,
        "variant": j["variant"],
    }


def write_model(directory: Path, jobs: list[dict], results: list[dict]) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "jobs.jsonl").write_text("".join(snap.dumps_json(j) for j in jobs), encoding="utf-8")
    (directory / "results.jsonl").write_text("".join(snap.dumps_json(r) for r in results), encoding="utf-8")
    snap.write_json(directory / "snapshot.json", {"manifest_sha256": MANIFEST_SHA})
    return directory


def flaky_keys(report: dict) -> list[tuple]:
    return [(f["repo"], f["unit"], f["name"], f["subtest"], f["variant"]) for f in report["flaky"]]


class DetectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_detect(self, jobs, results):
        return detect(write_model(self.tmp / "normalized", jobs, results))

    def test_retry_pass(self):
        j = job(RT, 10, 1, 101, "pg15", SHA_A, partition=2)
        name = "Realtime.PresenceTest test diff"
        unit = "test/realtime/presence_test.exs"
        report = self.run_detect(
            [j],
            [
                result(j, name, "fail", 5, unit=unit),
                result(j, name, "pass", 9, unit=unit, retry_attempt=2, inferred=True),
            ],
        )
        self.assertEqual(flaky_keys(report), [(RT, unit, name, None, "pg15")])
        entry = report["flaky"][0]
        self.assertEqual((entry["fail_count"], entry["pass_count"], entry["commits"]), (1, 1, 1))
        self.assertEqual([e["kind"] for e in entry["evidence"]], ["retry_pass"])
        evidence = entry["evidence"][0]
        self.assertEqual((evidence["repo"], evidence["tested_sha"], evidence["variant"]), (RT, SHA_A, "pg15"))
        self.assertEqual(
            evidence["observations"],
            [
                {"inferred": False, "job_id": 101, "log_line": 5, "partition": 2, "result": "fail", "retry_attempt": 1, "run_attempt": 1, "run_id": 10},
                {"inferred": True, "job_id": 101, "log_line": 9, "partition": 2, "result": "pass", "retry_attempt": 2, "run_attempt": 1, "run_id": 10},
            ],
        )

    def test_rerun_pass(self):
        a1 = job(AUTH, 20, 1, 201, "postgres", SHA_A)
        a2 = job(AUTH, 20, 2, 202, "postgres", SHA_A)
        report = self.run_detect([a1, a2], [result(a1, "TestToken", "fail", 3), result(a2, "TestToken", "pass", 4)])
        self.assertEqual(flaky_keys(report), [(AUTH, "internal/api", "TestToken", None, "postgres")])
        evidence = report["flaky"][0]["evidence"]
        self.assertEqual([e["kind"] for e in evidence], ["rerun_pass"])
        self.assertEqual([(o["job_id"], o["result"]) for o in evidence[0]["observations"]], [(201, "fail"), (202, "pass")])

    def test_pass_then_fail_in_a_rerun_is_same_commit(self):
        a1 = job(AUTH, 20, 1, 201, "postgres", SHA_A)
        a2 = job(AUTH, 20, 2, 202, "postgres", SHA_A)
        report = self.run_detect([a1, a2], [result(a1, "TestToken", "pass", 3), result(a2, "TestToken", "fail", 4)])
        self.assertEqual([e["kind"] for e in report["flaky"][0]["evidence"]], ["same_commit"])

    def test_same_commit(self):
        x = job(AUTH, 30, 1, 301, "orioledb", SHA_A)
        y = job(AUTH, 31, 1, 311, "orioledb", SHA_A)
        report = self.run_detect(
            [x, y],
            [
                result(x, "TestWatchNotify/EndToEnd", "fail", 7, unit="internal/reloader", subtest="EndToEnd"),
                result(y, "TestWatchNotify/EndToEnd", "pass", 8, unit="internal/reloader", subtest="EndToEnd"),
            ],
        )
        self.assertEqual(flaky_keys(report), [(AUTH, "internal/reloader", "TestWatchNotify/EndToEnd", "EndToEnd", "orioledb")])
        evidence = report["flaky"][0]["evidence"]
        self.assertEqual([e["kind"] for e in evidence], ["same_commit"])
        self.assertEqual({o["result"] for o in evidence[0]["observations"]}, {"pass", "fail"})

    def test_fail_and_pass_on_different_commits_is_not_flaky(self):
        x = job(AUTH, 30, 1, 301, "postgres", SHA_A)
        y = job(AUTH, 31, 1, 311, "postgres", SHA_B)
        report = self.run_detect([x, y], [result(x, "TestLogin", "fail", 7), result(y, "TestLogin", "pass", 8)])
        self.assertEqual(report["flaky"], [])

    def test_variant_only_failure_is_not_flaky(self):
        jobs = [job(AUTH, 40, 1, 400 + i, v, SHA_A) for i, v in enumerate(("multigres", "orioledb", "postgres"))]
        results = [result(jobs[0], "TestMFAVerify", "fail", 3)]
        results += [result(j, "TestMFAVerify", "pass", 3) for j in jobs[1:]]
        # A second commit with the same outcome per variant.
        jobs2 = [job(AUTH, 41, 1, 410 + i, v, SHA_B) for i, v in enumerate(("multigres", "orioledb", "postgres"))]
        results += [result(jobs2[0], "TestMFAVerify", "fail", 3)]
        results += [result(j, "TestMFAVerify", "pass", 3) for j in jobs2[1:]]
        report = self.run_detect(jobs + jobs2, results)
        self.assertEqual(report["flaky"], [])

    def test_mass_failure_job_is_ignored(self):
        mass = job(AUTH, 50, 1, 501, "postgres", SHA_A, flags=("mass_failure",))
        good = job(AUTH, 51, 1, 511, "postgres", SHA_A)
        names = [f"TestAdmin{i:02d}" for i in range(21)]
        results = [result(mass, n, "fail", i + 1) for i, n in enumerate(names)]
        results += [result(good, n, "pass", i + 1) for i, n in enumerate(names)]
        report = self.run_detect([mass, good], results)
        self.assertEqual(report["flaky"], [])

    def test_unusable_jobs_and_skips_are_ignored(self):
        x = job(AUTH, 60, 1, 601, "postgres", SHA_A)
        cancelled = job(AUTH, 61, 1, 611, "postgres", SHA_A, flags=("cancelled",))
        carried = job(AUTH, 62, 2, 621, "postgres", SHA_A, flags=("carried_over",))
        truncated = job(AUTH, 63, 1, 631, "postgres", SHA_A, flags=("truncated",))
        y = job(AUTH, 64, 1, 641, "postgres", SHA_A)
        results = [
            result(x, "TestA", "fail", 1),
            result(cancelled, "TestA", "pass", 1),
            result(carried, "TestA", "pass", 1),
            result(truncated, "TestA", "pass", 1),
            result(y, "TestA", "skip", 1),
        ]
        report = self.run_detect([x, cancelled, carried, truncated, y], results)
        self.assertEqual(report["flaky"], [])

    def test_retry_inconclusive_job_is_usable(self):
        x = job(RT, 70, 1, 701, "pg17", SHA_A, partition=1, flags=("retry_inconclusive",))
        y = job(RT, 71, 1, 711, "pg17", SHA_A, partition=1)
        unit = "test/realtime/a_test.exs"
        report = self.run_detect([x, y], [result(x, "M test a", "fail", 4, unit=unit), result(y, "M test a", "pass", 6, unit=unit, inferred=True)])
        self.assertEqual(len(report["flaky"]), 1)

    def test_report_header(self):
        report = self.run_detect([], [])
        self.assertEqual(
            report,
            {
                "flaky": [],
                "format": "criba-flaky/1",
                "params": {"mass_failure_threshold": 20, "min_distinct_commits": 1},
                "snapshot_sha256": MANIFEST_SHA,
            },
        )

    def test_order_and_determinism(self):
        r1 = job(RT, 80, 1, 801, "pg15", SHA_A, partition=1)
        a1 = job(AUTH, 81, 1, 811, "postgres", SHA_B)
        a2 = job(AUTH, 81, 2, 812, "postgres", SHA_B)
        a3 = job(AUTH, 82, 1, 821, "postgres", SHA_A)
        a4 = job(AUTH, 83, 1, 831, "postgres", SHA_A)
        unit = "test/realtime/a_test.exs"
        results = [
            result(r1, "M test z", "fail", 2, unit=unit),
            result(r1, "M test z", "pass", 9, unit=unit, retry_attempt=2, inferred=True),
            result(a1, "TestZ", "fail", 1),
            result(a2, "TestZ", "pass", 1),
            result(a3, "TestZ", "fail", 1),
            result(a4, "TestZ", "pass", 1),
            result(a3, "TestB", "fail", 2, subtest=None),
            result(a4, "TestB", "pass", 2, subtest=None),
        ]
        first = self.run_detect([r1, a1, a2, a3, a4], results)
        second = detect(write_model(self.tmp / "other", [a4, a3, a2, a1, r1], list(reversed(results))))
        self.assertEqual(snap.dumps_json(first), snap.dumps_json(second))
        self.assertEqual(
            flaky_keys(first),
            [(AUTH, "internal/api", "TestB", None, "postgres"), (AUTH, "internal/api", "TestZ", None, "postgres"), (RT, unit, "M test z", None, "pg15")],
        )
        z = first["flaky"][1]
        self.assertEqual(z["commits"], 2)
        self.assertEqual((z["fail_count"], z["pass_count"]), (2, 2))
        self.assertEqual([(e["tested_sha"], e["kind"]) for e in z["evidence"]], [(SHA_A, "same_commit"), (SHA_B, "rerun_pass")])

    def test_cli_writes_report(self):
        x = job(AUTH, 90, 1, 901, "postgres", SHA_A)
        y = job(AUTH, 91, 1, 911, "postgres", SHA_A)
        write_model(self.tmp / "out" / "normalized", [x, y], [result(x, "TestA", "fail", 1), result(y, "TestA", "pass", 1)])
        out_file = self.tmp / "flaky-report.json"
        for normalized in (self.tmp / "out" / "normalized", self.tmp / "out"):
            stdout, stderr = io.StringIO(), io.StringIO()
            code = cli.main(["detect", "--normalized", str(normalized), "--out", str(out_file)], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 0, stderr.getvalue())
            self.assertEqual(json.loads(stdout.getvalue()), {"flaky": 1})
            data = out_file.read_bytes()
            self.assertTrue(data.endswith(b"\n"))
            self.assertEqual(data.decode("utf-8"), snap.dumps_json(json.loads(data)))
            self.assertNotIn(str(self.tmp).encode(), data)

    def test_cli_missing_model_is_an_error(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = cli.main(["detect", "--normalized", str(self.tmp / "nothing"), "--out", str(self.tmp / "r.json")], stdout=stdout, stderr=stderr)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
