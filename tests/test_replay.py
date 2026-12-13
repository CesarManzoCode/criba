"""Replay and its metrics, `replay` subcommand and C10 verifier (CONTRACT §11, §13, §16)."""

import copy
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.config import load_config
from criba.replay import ReplayError, replay
from tests.test_detect import AUTH, MANIFEST_SHA, RT, job, result

ROOT = Path(__file__).resolve().parent.parent
RECOMPUTE = ROOT / "verify" / "recompute_replay.py"
VALIDATE = ROOT / "verify" / "validate_schema.py"
SCHEMA = ROOT / "schemas" / "replay-report.schema.json"

SHA_A, SHA_B, SHA_C, SHA_D, SHA_E = "a" * 40, "b" * 40, "c" * 40, "d" * 40, "e" * 40
API, MODELS, STORAGE = "internal/api", "internal/models", "internal/storage"
RT_UNITS = ["test/realtime/api_test.exs", "test/realtime/presence_test.exs", "test/realtime/tenants_test.exs"]


def run(repo, run_id, run_attempt, created_at):
    return {
        "conclusion": "failure",
        "created_at": created_at,
        "event": "push",
        "head_branch": "main",
        "head_sha": "0" * 40,
        "repo": repo,
        "run_attempt": run_attempt,
        "run_id": run_id,
        "run_started_at": created_at,
    }


def package(j, unit, duration_ms, log_line):
    return {
        "duration_ms": duration_ms,
        "job_id": j["job_id"],
        "log_line": log_line,
        "repo": j["repo"],
        "result": "ok",
        "run_attempt": j["run_attempt"],
        "run_id": j["run_id"],
        "unit": unit,
    }


def exunit_job(run_id, job_id, variant, partition, tested_sha, finished_ms):
    j = job(RT, run_id, 1, job_id, variant, tested_sha, partition=partition)
    j["summary"] = {"doctests": 0, "excluded": 0, "failures": 0, "finished_ms": finished_ms, "tests": 100}
    return j


def change(repo, tested_sha, t, run_ids):
    return {
        "base_sha": None,
        "event": "push",
        "files": [],
        "files_truncated": False,
        "head_sha": tested_sha,
        "repo": repo,
        "run_ids": run_ids,
        "t": t,
        "tested_sha": tested_sha,
    }


def selection(repo, tested_sha, t, universe, selected):
    return {
        "repo": repo,
        "run_all": False,
        "selected": [{"reasons": ["changed_package"], "unit": u} for u in sorted(selected)],
        "t": t,
        "tested_sha": tested_sha,
        "universe": sorted(universe),
    }


def key(repo, tested_sha, variant, unit, name, subtest=None):
    return {"name": name, "repo": repo, "subtest": subtest, "tested_sha": tested_sha, "unit": unit, "variant": variant}


def flaky_entry(repo, unit, name, variant):
    return {
        "commits": 1,
        "evidence": [],
        "fail_count": 1,
        "name": name,
        "pass_count": 1,
        "repo": repo,
        "subtest": None,
        "unit": unit,
        "variant": variant,
    }


# Change A (auth, run 1): TestApi fails in a selected package -> real
# failure that was chosen.
JA = job(AUTH, 1, 1, 11, "postgres", SHA_A)
# Change B (auth, run 2, re-run in attempt 2):
# - TestModels fails in a package that is not selected -> escape; its
#   subtest also fails but is not a top-level identity;
# - TestFlaky fails in a package that is not selected, but it is flaky in
#   the report -> neither a real failure nor an escape;
# - TestApi fails in attempt 1 and passes in attempt 2 -> not real.
JB = job(AUTH, 2, 1, 21, "postgres", SHA_B)
JB2 = job(AUTH, 2, 2, 22, "postgres", SHA_B)
# Change C (auth, run 3): the OrioleDB job of attempt 1 was cancelled.
JC = job(AUTH, 3, 1, 31, "postgres", SHA_C)
JC2 = job(AUTH, 3, 1, 32, "orioledb", SHA_C, flags=("cancelled",))
# Change D (realtime, run 4): two variants, pg15 in two partitions.
JD1 = exunit_job(4, 41, "pg15", 1, SHA_D, 10000)
JD2 = exunit_job(4, 42, "pg15", 2, SHA_D, 5001)
JD3 = exunit_job(4, 43, "pg17", 1, SHA_D, 7000)

T_A, T_B, T_C, T_D = "2026-11-03T10:00:00Z", "2026-11-03T11:00:00Z", "2026-11-03T12:00:00Z", "2026-11-03T13:00:00Z"
GO_UNITS = {API, MODELS, STORAGE}

RUNS = [
    run(AUTH, 1, 1, T_A),
    run(AUTH, 2, 1, T_B),
    run(AUTH, 2, 2, T_B),
    run(AUTH, 3, 1, T_C),
    run(RT, 4, 1, T_D),
]
JOBS = [JA, JB, JB2, JC, JC2, JD1, JD2, JD3]
RESULTS = [
    result(JA, "TestApi", "fail", 1, unit=API),
    result(JB, "TestApi", "fail", 1, unit=API),
    result(JB, "TestModels/case", "fail", 3, unit=MODELS, subtest="case"),
    result(JB, "TestModels", "fail", 4, unit=MODELS),
    result(JB, "TestFlaky", "fail", 6, unit=STORAGE),
    result(JB2, "TestApi", "pass", 1, unit=API),
    result(JC, "TestBroken", "fail", 1, unit=MODELS),
    result(JC2, "TestBroken", "fail", 1, unit=MODELS),
]
PACKAGES = [
    package(JA, API, 4000, 2),
    package(JA, MODELS, 3000, 3),
    package(JA, STORAGE, 2000, 4),
    package(JB, API, 4000, 2),
    package(JB, MODELS, 3000, 5),
    package(JB, STORAGE, 1000, 7),
    package(JB2, API, 4000, 2),
    package(JC, MODELS, 3000, 2),
    package(JC2, MODELS, 3000, 2),
]
CHANGES = [
    change(AUTH, SHA_A, T_A, [1]),
    change(AUTH, SHA_B, T_B, [2]),
    change(AUTH, SHA_C, T_C, [3]),
    change(RT, SHA_D, T_D, [4]),
]
FLAKY = {
    "flaky": [flaky_entry(AUTH, STORAGE, "TestFlaky", "postgres")],
    "format": "criba-flaky/1",
    "params": {"mass_failure_threshold": 20, "min_distinct_commits": 1},
    "snapshot_sha256": MANIFEST_SHA,
}


def selections(b_selected=(API,)):
    return [
        selection(AUTH, SHA_A, T_A, GO_UNITS, [API]),
        selection(AUTH, SHA_B, T_B, GO_UNITS, b_selected),
        selection(AUTH, SHA_C, T_C, GO_UNITS, [MODELS]),
        selection(RT, SHA_D, T_D, RT_UNITS, [RT_UNITS[0]]),
    ]


def write_jsonl(path: Path, rows) -> None:
    path.write_text("".join(snap.dumps_json(r) for r in rows), encoding="utf-8")


def write_model(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    write_jsonl(directory / "runs.jsonl", RUNS)
    write_jsonl(directory / "jobs.jsonl", JOBS)
    write_jsonl(directory / "results.jsonl", RESULTS)
    write_jsonl(directory / "packages.jsonl", PACKAGES)
    write_jsonl(directory / "changes.jsonl", CHANGES)
    snap.write_json(directory / "snapshot.json", {"manifest_sha256": MANIFEST_SHA})
    return directory


class ReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.model = write_model(cls.tmp / "normalized")
        cls.report = replay(cls.model, FLAKY, selections(), load_config())
        cls.rows = {r["tested_sha"]: r for r in cls.report["changes"]}

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_replay_set_and_exclusion_by_cancelled_job(self):
        self.assertEqual([r["tested_sha"] for r in self.report["changes"]], [SHA_A, SHA_B, SHA_D])
        self.assertEqual(self.report["excluded"], {"cancelled": 1})
        self.assertNotIn(SHA_C, self.rows)

    def test_real_failure_chosen(self):
        a = self.rows[SHA_A]
        self.assertEqual(a["real_failures"], [key(AUTH, SHA_A, "postgres", API, "TestApi")])
        self.assertEqual(a["escaped"], [])
        self.assertEqual((a["baseline_ms"], a["saved_ms"]), (9000, 5000))
        self.assertEqual((a["selected"], a["universe"]), (1, 3))

    def test_real_failure_escaped_and_flaky_is_not_an_escape(self):
        b = self.rows[SHA_B]
        escaped = key(AUTH, SHA_B, "postgres", MODELS, "TestModels")
        # TestApi passes in attempt 2, TestFlaky is flaky, the subtest is not
        # top-level: only TestModels is a real failure, and it escaped.
        self.assertEqual(b["real_failures"], [escaped])
        self.assertEqual(b["escaped"], [escaped])
        # Only attempt 1 counts: models and storage were not selected.
        self.assertEqual((b["baseline_ms"], b["saved_ms"]), (8000, 4000))

    def test_flaky_in_another_variant_is_not_a_real_failure(self):
        flaky = dict(FLAKY, flaky=FLAKY["flaky"] + [flaky_entry(AUTH, MODELS, "TestModels", "orioledb")])
        report = replay(self.model, flaky, selections(), load_config())
        b = next(r for r in report["changes"] if r["tested_sha"] == SHA_B)
        self.assertEqual((b["real_failures"], b["escaped"]), ([], []))
        self.assertEqual(report["totals"]["changes_with_real_failure"], 1)

    def test_exunit_saving_by_variant_with_integer_division(self):
        d = self.rows[SHA_D]
        # pg15: (10000 + 5001) * 2 // 3 = 10000; pg17: 7000 * 2 // 3 = 4666.
        # Over the whole suite it would be 22001 * 2 // 3 = 14667.
        self.assertEqual((d["baseline_ms"], d["saved_ms"]), (22001, 14666))
        self.assertEqual((d["selected"], d["universe"]), (1, 3))
        self.assertEqual(d["real_failures"], [])

    def test_totals_and_by_repo(self):
        self.assertEqual(
            self.report["totals"],
            {
                "baseline_ms": 39001,
                "changes": 3,
                "changes_with_escape": 1,
                "changes_with_real_failure": 2,
                "escape_rate": 0.5,
                "escaped_failures": 1,
                "real_failures": 2,
                "saved_ms": 23666,
                "saving_ratio": round(23666 / 39001, 6),
            },
        )
        self.assertEqual(sorted(self.report["by_repo"]), [AUTH, RT])
        auth = self.report["by_repo"][AUTH]
        self.assertEqual((auth["changes"], auth["baseline_ms"], auth["saved_ms"]), (2, 17000, 9000))
        self.assertEqual(auth["saving_ratio"], round(9000 / 17000, 6))
        self.assertEqual(self.report["by_repo"][RT]["escape_rate"], 0.0)
        self.assertEqual(self.report["snapshot_sha256"], MANIFEST_SHA)
        self.assertEqual(self.report["format"], "criba-replay/1")

    def test_attempt_without_jobs_does_not_exclude_the_change(self):
        # A pull request from a fork: attempt 1 is `action_required` and has
        # no jobs; once approved it runs as attempt 2 (§5.1, §13).
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "normalized"
            write_model(model)
            je = job(AUTH, 5, 2, 52, "postgres", SHA_E)
            t_e = "2026-11-03T14:00:00Z"
            runs = RUNS + [dict(run(AUTH, 5, 1, t_e), conclusion="action_required"), run(AUTH, 5, 2, t_e)]
            write_jsonl(model / "runs.jsonl", runs)
            write_jsonl(model / "jobs.jsonl", JOBS + [je])
            write_jsonl(model / "results.jsonl", RESULTS + [result(je, "TestModels", "fail", 3, unit=MODELS)])
            write_jsonl(model / "packages.jsonl", PACKAGES + [package(je, API, 4000, 2), package(je, MODELS, 3000, 3)])
            write_jsonl(model / "changes.jsonl", CHANGES + [change(AUTH, SHA_E, t_e, [5])])
            sels = selections() + [selection(AUTH, SHA_E, t_e, GO_UNITS, [MODELS])]
            report = replay(model, FLAKY, sels, load_config())
        e = {r["tested_sha"]: r for r in report["changes"]}[SHA_E]
        self.assertEqual(report["excluded"], {"cancelled": 1})
        self.assertEqual((e["baseline_ms"], e["saved_ms"]), (7000, 4000))
        self.assertEqual(e["real_failures"], [key(AUTH, SHA_E, "postgres", MODELS, "TestModels")])
        self.assertEqual(e["escaped"], [])

    def test_run_without_any_job_is_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = Path(tmp) / "normalized"
            write_model(model)
            t_e = "2026-11-03T14:00:00Z"
            write_jsonl(model / "runs.jsonl", RUNS + [dict(run(AUTH, 5, 1, t_e), conclusion="action_required")])
            write_jsonl(model / "changes.jsonl", CHANGES + [change(AUTH, SHA_E, t_e, [5])])
            sels = selections() + [selection(AUTH, SHA_E, t_e, GO_UNITS, [])]
            report = replay(model, FLAKY, sels, load_config())
        self.assertEqual(report["excluded"], {"cancelled": 1, "no_first_attempt": 1})

    def test_missing_selection_and_foreign_flaky_report_are_errors(self):
        with self.assertRaises(ReplayError):
            replay(self.model, FLAKY, selections()[:-1], load_config())
        other = dict(FLAKY, snapshot_sha256="e" * 64)
        with self.assertRaises(ReplayError):
            replay(self.model, other, selections(), load_config())

    def test_schema(self):
        path = self.tmp / "replay-report.json"
        snap.write_json(path, self.report)
        proc = subprocess.run([sys.executable, str(VALIDATE), str(SCHEMA), str(path)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_cli_is_deterministic(self):
        flaky = self.tmp / "flaky-report.json"
        sel = self.tmp / "selections.jsonl"
        snap.write_json(flaky, FLAKY)
        write_jsonl(sel, selections())
        outputs = []
        for name in ("one.json", "two.json"):
            out = self.tmp / name
            code = cli.main(
                ["replay", "--normalized", str(self.tmp), "--flaky", str(flaky), "--selections", str(sel), "--out", str(out)],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            )
            self.assertEqual(code, 0)
            outputs.append(out.read_bytes())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(json.loads(outputs[0]), self.report)


class RecomputeReplayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        model = write_model(self.tmp / "normalized")
        # B also selects internal/models: nothing escapes and the thresholds hold.
        self.good = replay(model, FLAKY, selections(b_selected=(API, MODELS)), load_config())

    def tearDown(self):
        self._tmp.cleanup()

    def recompute(self, report: dict) -> subprocess.CompletedProcess:
        path = self.tmp / "replay-report.json"
        snap.write_json(path, report)
        return subprocess.run([sys.executable, str(RECOMPUTE), str(path)], capture_output=True, text=True)

    def test_correct_report_passes(self):
        self.assertEqual(self.good["totals"]["escape_rate"], 0.0)
        proc = self.recompute(self.good)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("differences: 0", proc.stdout)
        self.assertIn("thresholds_not_met: 0", proc.stdout)

    def test_altered_saved_ms_fails(self):
        bad = copy.deepcopy(self.good)
        bad["changes"][0]["saved_ms"] += 1
        proc = self.recompute(bad)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("totals.saved_ms", proc.stdout)
        self.assertIn(f"by_repo.{AUTH}.saved_ms", proc.stdout)

    def test_threshold_not_met_fails(self):
        model = self.tmp / "normalized"
        report = replay(model, FLAKY, selections(), load_config())
        proc = self.recompute(report)
        self.assertEqual(proc.returncode, 1, proc.stdout)
        self.assertIn("differences: 0", proc.stdout)
        self.assertIn("FAIL threshold: escape_rate 0.5 > 0.1", proc.stdout)


if __name__ == "__main__":
    unittest.main()
