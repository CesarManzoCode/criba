"""`run` subcommand: every output of CONTRACT §3, byte-identical across runs (§3, C13)."""

import io
import json
import tempfile
import unittest
from pathlib import Path

from criba import cli

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = ROOT / "fixtures" / "synthetic" / "snapshot"

OUTPUTS = (
    "normalized/runs.jsonl",
    "normalized/jobs.jsonl",
    "normalized/results.jsonl",
    "normalized/packages.jsonl",
    "normalized/changes.jsonl",
    "normalized/tree.json",
    "normalized/snapshot.json",
    "flaky-report.json",
    "selections.jsonl",
    "replay-report.json",
    "cost-report.json",
    "flaky-report.md",
    "replay-report.md",
)


def files(directory: Path) -> dict[str, bytes]:
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in sorted(directory.rglob("*")) if p.is_file()}


def run(out: Path) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    code = cli.main(["run", "--snapshot", str(SNAPSHOT), "--out", str(out)], stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()


class RunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        tmp = Path(cls._tmp.name)
        cls.first, cls.second = tmp / "a", tmp / "b"
        cls.runs = [run(cls.first), run(cls.second)]

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_exits_with_zero(self):
        for code, _, stderr in self.runs:
            self.assertEqual(code, 0, stderr)

    def test_writes_every_output(self):
        written = files(self.first)
        for name in OUTPUTS:
            self.assertIn(name, written)
            self.assertTrue(written[name], name)

    def test_two_runs_are_byte_identical(self):
        self.assertEqual(files(self.first), files(self.second))

    def test_reports_match_the_subcommands(self):
        flaky = json.loads((self.first / "flaky-report.json").read_text(encoding="utf-8"))
        replay = json.loads((self.first / "replay-report.json").read_text(encoding="utf-8"))
        cost = json.loads((self.first / "cost-report.json").read_text(encoding="utf-8"))
        self.assertEqual(flaky["format"], "criba-flaky/1")
        self.assertEqual(replay["format"], "criba-replay/1")
        self.assertEqual(cost["format"], "criba-cost/1")
        summary = json.loads(self.runs[0][1])
        self.assertEqual(summary, {"cost": cost["totals"], "flaky": len(flaky["flaky"]), "replay": replay["totals"]})

    def test_no_absolute_paths(self):
        for name, data in files(self.first).items():
            self.assertNotIn(str(self.first).encode("utf-8"), data, name)
            self.assertNotIn(str(ROOT).encode("utf-8"), data, name)

    def test_missing_snapshot_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            stdout, stderr = io.StringIO(), io.StringIO()
            code = cli.main(["run", "--snapshot", str(Path(tmp) / "nope"), "--out", str(Path(tmp) / "out")], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 1)
            self.assertIn("criba: run", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
