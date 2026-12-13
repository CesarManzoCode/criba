"""`verify/peak_rss.py` (C14), `verify/check_offline.py` (C13) and the lines of `verify/accept.py` (§16)."""

import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PEAK = ROOT / "verify" / "peak_rss.py"
OFFLINE = ROOT / "verify" / "check_offline.py"
SNAPSHOT = ROOT / "fixtures" / "synthetic" / "snapshot"

TIME_OUTPUT = """\tCommand being timed: "python3 verify/accept.py"
\tUser time (seconds): 10.00
\tMaximum resident set size (kbytes): {peak}
\tExit status: 0
"""


def load_accept():
    spec = importlib.util.spec_from_file_location("accept", ROOT / "verify" / "accept.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def peak(text: str, limit: str = "1048576") -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "accept.time"
        path.write_text(text, encoding="utf-8")
        return subprocess.run([sys.executable, str(PEAK), str(path), limit], capture_output=True, text=True)


class PeakRssTest(unittest.TestCase):
    def test_under_the_limit_passes(self):
        proc = peak(TIME_OUTPUT.format(peak=204800))
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(proc.stdout.startswith("PASS C14: "), proc.stdout)

    def test_at_the_limit_passes(self):
        self.assertEqual(peak(TIME_OUTPUT.format(peak=1048576)).returncode, 0)

    def test_over_the_limit_fails(self):
        proc = peak(TIME_OUTPUT.format(peak=1048577))
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith("FAIL C14: "), proc.stdout)

    def test_missing_line_fails(self):
        proc = peak("\tExit status: 0\n")
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith("FAIL C14: "), proc.stdout)

    def test_missing_file_fails(self):
        proc = subprocess.run([sys.executable, str(PEAK), "/nonexistent/accept.time", "1048576"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertTrue(proc.stdout.startswith("FAIL C14: "), proc.stdout)


class AcceptLinesTest(unittest.TestCase):
    def setUp(self):
        self.accept = load_accept()

    def test_pass_fail_and_skip(self):
        self.assertEqual(self.accept.line("C3", 0, "ok\n"), "PASS C3")
        self.assertEqual(self.accept.line("C13", 77, "SKIP: no unshare\n"), "SKIP C13: 77")
        self.assertEqual(self.accept.line("C7", 1, "false_evidence: 2\nflaky_without_evidence: 0\n\n"), "FAIL C7: flaky_without_evidence: 0")
        self.assertEqual(self.accept.line("C9", 1, ""), "FAIL C9: exited with 1")

    def test_first_failure(self):
        self.assertEqual(self.accept.first_failure([(0, "a"), (1, "b"), (2, "c")]), (1, "b"))
        self.assertEqual(self.accept.first_failure([(0, "a")]), (0, ""))


class CheckOfflineTest(unittest.TestCase):
    def test_synthetic_snapshot_is_identical_offline_or_skipped(self):
        proc = subprocess.run([sys.executable, str(OFFLINE), str(SNAPSHOT)], capture_output=True, text=True)
        self.assertIn(proc.returncode, (0, 77), proc.stdout + proc.stderr)
        if proc.returncode == 0:
            self.assertIn("identical files", proc.stdout)

    def test_missing_snapshot_fails_or_is_skipped(self):
        proc = subprocess.run([sys.executable, str(OFFLINE), "/nonexistent/snapshot"], capture_output=True, text=True)
        self.assertIn(proc.returncode, (1, 77), proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
