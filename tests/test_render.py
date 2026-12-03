"""Markdown reports of `run` (CONTRACT §3, §10, §13, §14)."""

import io
import json
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba.render import code, job_url, render_flaky, render_replay

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "fixtures" / "synthetic" / "snapshot"
SHA = "a" * 40
AUTH, RT = "supabase/auth", "supabase/realtime"


def observation(run_id, run_attempt, job_id, result, retry_attempt=1, inferred=False, partition=None, log_line=10):
    return {
        "inferred": inferred,
        "job_id": job_id,
        "log_line": log_line,
        "partition": partition,
        "result": result,
        "retry_attempt": retry_attempt,
        "run_attempt": run_attempt,
        "run_id": run_id,
    }


FLAKY = {
    "format": "criba-flaky/1",
    "snapshot_sha256": "f" * 64,
    "params": {"mass_failure_threshold": 20, "min_distinct_commits": 1},
    "flaky": [
        {
            "commits": 1,
            "evidence": [
                {
                    "kind": "rerun_pass",
                    "observations": [observation(11, 1, 101, "fail"), observation(11, 2, 102, "pass")],
                    "repo": AUTH,
                    "tested_sha": SHA,
                    "variant": "postgres",
                }
            ],
            "fail_count": 1,
            "name": "TestHookTimeout/slow",
            "pass_count": 1,
            "repo": AUTH,
            "subtest": "slow",
            "unit": "internal/hooks",
            "variant": "postgres",
        },
        {
            "commits": 1,
            "evidence": [
                {
                    "kind": "retry_pass",
                    "observations": [
                        observation(22, 1, 201, "fail", partition=3),
                        observation(22, 1, 201, "pass", retry_attempt=2, inferred=True, partition=3, log_line=40),
                    ],
                    "repo": RT,
                    "tested_sha": SHA,
                    "variant": "pg17",
                }
            ],
            "fail_count": 1,
            "name": "Realtime.PresenceTest test tracks | untracks",
            "pass_count": 1,
            "repo": RT,
            "subtest": None,
            "unit": "test/realtime/presence_test.exs",
            "variant": "pg17",
        },
    ],
}

COST = {
    "format": "criba-cost/1",
    "snapshot_sha256": "f" * 64,
    "per_test": [
        {"attributed_ms": 61000, "name": "TestHookTimeout/slow", "repo": AUTH, "reruns": 1, "retries": 0, "subtest": "slow", "unit": "internal/hooks", "variant": "postgres"},
        {"attributed_ms": 4321, "name": "Realtime.PresenceTest test tracks | untracks", "repo": RT, "reruns": 0, "retries": 1, "subtest": None, "unit": "test/realtime/presence_test.exs", "variant": "pg17"},
    ],
    "totals": {"attributed_minutes": 1.09, "attributed_ms": 65321, "reruns": 1, "retries": 1},
}

TOTALS = {
    "baseline_ms": 987654,
    "changes": 7,
    "changes_with_escape": 1,
    "changes_with_real_failure": 3,
    "escape_rate": 0.333333,
    "escaped_failures": 1,
    "real_failures": 4,
    "saved_ms": 345678,
    "saving_ratio": 0.349999,
}

ESCAPED_KEY = {"name": "TestSignupRace", "repo": AUTH, "subtest": None, "tested_sha": SHA, "unit": "internal/api", "variant": "orioledb"}

REPLAY = {
    "format": "criba-replay/1",
    "snapshot_sha256": "f" * 64,
    "by_repo": {AUTH: TOTALS},
    "changes": [
        {
            "baseline_ms": 1000,
            "escaped": [ESCAPED_KEY],
            "real_failures": [ESCAPED_KEY],
            "repo": AUTH,
            "saved_ms": 400,
            "selected": 2,
            "t": "2026-11-10T12:00:00Z",
            "tested_sha": SHA,
            "universe": 9,
        },
        {
            "baseline_ms": 2000,
            "escaped": [],
            "real_failures": [],
            "repo": AUTH,
            "saved_ms": 0,
            "selected": 9,
            "t": "2026-11-11T12:00:00Z",
            "tested_sha": "b" * 40,
            "universe": 9,
        },
    ],
    "excluded": {"cancelled": 2, "mixed_commits": 1},
    "totals": TOTALS,
}


class RenderFlakyTest(unittest.TestCase):
    def setUp(self):
        self.md = render_flaky(FLAKY, COST)

    def test_names_every_flaky_test(self):
        for entry in FLAKY["flaky"]:
            self.assertIn(code(entry["name"]), self.md)
        self.assertIn("Realtime.PresenceTest test tracks \\| untracks", self.md)

    def test_links_every_job_of_the_evidence(self):
        self.assertIn(job_url(AUTH, 11, 101), self.md)
        self.assertIn(job_url(AUTH, 11, 102), self.md)
        self.assertIn("https://github.com/supabase/realtime/actions/runs/22/job/201", self.md)

    def test_shows_the_cost_totals(self):
        self.assertIn("| Pruebas intermitentes | 2 |", self.md)
        self.assertIn("65321", self.md)
        self.assertIn("1.09", self.md)
        self.assertIn("61000", self.md)
        self.assertIn("4321", self.md)

    def test_marks_inferred_passes(self):
        self.assertIn("pasa (inferido)", self.md)

    def test_is_deterministic(self):
        self.assertEqual(self.md, render_flaky(json.loads(json.dumps(FLAKY)), json.loads(json.dumps(COST))))
        self.assertTrue(self.md.endswith("\n"))

    def test_empty_report(self):
        md = render_flaky(dict(FLAKY, flaky=[]), dict(COST, per_test=[], totals={"attributed_minutes": 0, "attributed_ms": 0, "reruns": 0, "retries": 0}))
        self.assertIn("No hay pruebas intermitentes", md)


class RenderReplayTest(unittest.TestCase):
    def setUp(self):
        self.md = render_replay(REPLAY)

    def test_shows_every_total(self):
        for value in TOTALS.values():
            self.assertIn(str(value), self.md)

    def test_lists_the_escaped_changes(self):
        self.assertIn(SHA, self.md)
        self.assertIn("`TestSignupRace`", self.md)
        self.assertIn("https://github.com/supabase/auth/commit/" + SHA, self.md)
        self.assertNotIn("b" * 40, self.md)

    def test_lists_the_exclusions(self):
        self.assertIn("| `cancelled` | 2 |", self.md)
        self.assertIn("| `mixed_commits` | 1 |", self.md)

    def test_without_escapes(self):
        clean = dict(REPLAY, changes=[REPLAY["changes"][1]])
        self.assertIn("Ningún cambio reproducido dejó escapar", render_replay(clean))


class RenderSyntheticTest(unittest.TestCase):
    """The Markdown that `run` writes on the synthetic history."""

    def test_reports_name_every_flaky_test_and_the_totals(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            code_ = cli.main(["run", "--snapshot", str(SNAPSHOT), "--out", str(out)], stdout=io.StringIO(), stderr=io.StringIO())
            self.assertEqual(code_, 0)
            flaky = json.loads((out / "flaky-report.json").read_text(encoding="utf-8"))
            replay = json.loads((out / "replay-report.json").read_text(encoding="utf-8"))
            cost = json.loads((out / "cost-report.json").read_text(encoding="utf-8"))
            flaky_md = (out / "flaky-report.md").read_text(encoding="utf-8")
            replay_md = (out / "replay-report.md").read_text(encoding="utf-8")
        self.assertTrue(flaky["flaky"])
        for entry in flaky["flaky"]:
            self.assertIn(code(entry["name"]), flaky_md)
            for e in entry["evidence"]:
                for o in e["observations"]:
                    self.assertIn(job_url(e["repo"], o["run_id"], o["job_id"]), flaky_md)
        self.assertIn(str(cost["totals"]["attributed_ms"]), flaky_md)
        for value in replay["totals"].values():
            self.assertIn(str(value), replay_md)
        for change in replay["changes"]:
            if change["escaped"]:
                self.assertIn(change["tested_sha"], replay_md)


if __name__ == "__main__":
    unittest.main()
