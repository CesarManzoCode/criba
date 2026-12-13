"""C7: `verify/check_evidence.py` accepts true evidence and rejects altered copies (CONTRACT §10, §16, D21)."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from criba import snapshot as snap
from criba.detect import detect
from tests.test_detect import AUTH, RT, SHA_A, SHA_B, job, result, write_model

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "verify" / "check_evidence.py"
UNIT_RT = "test/realtime/presence_test.exs"


def counts(stdout: str) -> tuple[int, int]:
    values = {}
    for line in stdout.splitlines():
        key, _, value = line.partition(": ")
        if key in ("false_evidence", "flaky_without_evidence"):
            values[key] = int(value)
    return values["false_evidence"], values["flaky_without_evidence"]


class CheckEvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        r1 = job(RT, 10, 1, 101, "pg15", SHA_A, partition=2)
        a1 = job(AUTH, 20, 1, 201, "postgres", SHA_A)
        a2 = job(AUTH, 20, 2, 202, "postgres", SHA_A)
        x = job(AUTH, 30, 1, 301, "orioledb", SHA_B)
        y = job(AUTH, 31, 1, 311, "orioledb", SHA_B)
        self.jobs = [r1, a1, a2, x, y]
        results = [
            result(r1, "Realtime.PresenceTest test diff", "fail", 5, unit=UNIT_RT),
            result(r1, "Realtime.PresenceTest test diff", "pass", 9, unit=UNIT_RT, retry_attempt=2, inferred=True),
            result(a1, "TestToken", "fail", 3),
            result(a2, "TestToken", "pass", 4),
            result(x, "TestWatchNotify/EndToEnd", "fail", 7, unit="internal/reloader", subtest="EndToEnd"),
            result(y, "TestWatchNotify/EndToEnd", "pass", 8, unit="internal/reloader", subtest="EndToEnd"),
        ]
        self.normalized = write_model(self.tmp / "out" / "normalized", self.jobs, results)
        self.report = detect(self.normalized)
        self.kinds = {e["kind"]: (i, 0) for i, f in enumerate(self.report["flaky"]) for e in f["evidence"][:1]}

    def tearDown(self):
        self._tmp.cleanup()

    def run_check(self, report: dict, normalized: Path | None = None) -> tuple[int, str]:
        path = self.tmp / "report.json"
        snap.write_json(path, report)
        proc = subprocess.run([sys.executable, str(SCRIPT), str(normalized or self.normalized), str(path)], capture_output=True, text=True)
        return proc.returncode, proc.stdout

    def evidence(self, report: dict, kind: str) -> dict:
        i, j = self.kinds[kind]
        return report["flaky"][i]["evidence"][j]

    def test_correct_report_passes(self):
        self.assertEqual(sorted(self.kinds), ["rerun_pass", "retry_pass", "same_commit"])
        for normalized in (self.normalized, self.normalized.parent):
            code, out = self.run_check(self.report, normalized)
            self.assertEqual(code, 0, out)
            self.assertEqual(counts(out), (0, 0))

    def test_altered_observation_is_false(self):
        for field, change in (("log_line", lambda v: v + 1), ("inferred", lambda v: not v), ("job_id", lambda v: v + 1), ("retry_attempt", lambda v: 3 - v)):
            with self.subTest(field=field):
                bad = copy.deepcopy(self.report)
                obs = self.evidence(bad, "retry_pass")["observations"][1]
                obs[field] = change(obs[field])
                code, out = self.run_check(bad)
                self.assertEqual(code, 1, out)
                self.assertEqual(counts(out), (1, 1))

    def test_altered_tested_sha_or_identity_is_false(self):
        bad = copy.deepcopy(self.report)
        self.evidence(bad, "same_commit")["tested_sha"] = SHA_A
        code, out = self.run_check(bad)
        self.assertEqual((code, counts(out)), (1, (1, 1)))

        bad = copy.deepcopy(self.report)
        i, _ = self.kinds["rerun_pass"]
        bad["flaky"][i]["unit"] = "internal/other"
        code, out = self.run_check(bad)
        self.assertEqual((code, counts(out)), (1, (1, 1)))

    def test_wrong_kind_is_false(self):
        for kind, wrong in (("retry_pass", "same_commit"), ("retry_pass", "rerun_pass"), ("same_commit", "rerun_pass"), ("same_commit", "retry_pass"), ("rerun_pass", "retry_pass")):
            with self.subTest(kind=kind, wrong=wrong):
                bad = copy.deepcopy(self.report)
                self.evidence(bad, kind)["kind"] = wrong
                code, out = self.run_check(bad)
                self.assertEqual(code, 1, out)
                self.assertEqual(counts(out), (1, 1))

    def test_only_fails_is_false(self):
        bad = copy.deepcopy(self.report)
        ev = self.evidence(bad, "same_commit")
        ev["observations"] = [o for o in ev["observations"] if o["result"] == "fail"]
        code, out = self.run_check(bad)
        self.assertEqual((code, counts(out)), (1, (1, 1)))

    def test_flaky_without_evidence(self):
        bad = copy.deepcopy(self.report)
        i, _ = self.kinds["rerun_pass"]
        bad["flaky"][i]["evidence"] = []
        code, out = self.run_check(bad)
        self.assertEqual(code, 1, out)
        self.assertEqual(counts(out), (0, 1))

    def test_unusable_job_is_false(self):
        jobs = [dict(j, flags=["mass_failure"]) if j["job_id"] == 311 else j for j in self.jobs]
        other = self.tmp / "other" / "normalized"
        other.mkdir(parents=True)
        (other / "jobs.jsonl").write_text("".join(snap.dumps_json(j) for j in jobs), encoding="utf-8")
        (other / "results.jsonl").write_bytes((self.normalized / "results.jsonl").read_bytes())
        code, out = self.run_check(self.report, other)
        self.assertEqual((code, counts(out)), (1, (1, 1)))

    def test_missing_inputs(self):
        code, out = self.run_check(self.report, self.tmp / "nothing")
        self.assertEqual(code, 1)
        proc = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
