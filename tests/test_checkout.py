"""Tested commit from `actions/checkout` lines (CONTRACT §6)."""

import unittest

from criba.checkout import checkout_info, strip_timestamp, tested_change

TESTED = "3f1c2a9d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39"
HEAD = "c1652fc0b1a2c3d4e5f60718293a4b5c6d7e8f90"
BASE = "52e120c9f8e7d6c5b4a3928170f6e5d4c3b2a190"
ATTEMPT_HEAD = "0123456789abcdef0123456789abcdef01234567"


def _log(lines, timestamps=True, bom=False):
    out = []
    for i, line in enumerate(lines):
        prefix = f"2026-11-14T10:{i // 60:02d}:{i % 60:02d}.1234567Z " if timestamps else ""
        out.append(prefix + line + "\n")
    text = "".join(out)
    return ("﻿" + text if bom else text).encode()


PR_LINES = [
    "##[group]Run actions/checkout@v5",
    "[command]/usr/bin/git checkout --progress --force refs/remotes/pull/412/merge",
    f"HEAD is now at {TESTED[:7]} Merge {HEAD} into {BASE}",
    "##[endgroup]",
    "[command]/usr/bin/git log -1 --format=%H",
    TESTED,
    "##[group]Run make test",
]

PUSH_LINES = [
    "##[group]Run actions/checkout@v5",
    "[command]/usr/bin/git checkout --progress --force -B master refs/remotes/origin/master",
    "Switched to a new branch 'master'",
    "[command]/usr/bin/git log -1 --format=%H",
    TESTED,
    "##[group]Run make test",
]


class CheckoutTest(unittest.TestCase):
    def test_strip_timestamp(self):
        self.assertEqual(strip_timestamp("2026-11-14T10:00:00.1234567Z ok  \tpkg\t1.0s"), "ok  \tpkg\t1.0s")
        self.assertEqual(strip_timestamp("﻿2026-11-14T10:00:00.1234567Z x"), "x")
        self.assertEqual(strip_timestamp("no prefix"), "no prefix")

    def test_pull_request_with_timestamps(self):
        info = checkout_info(_log(PR_LINES, bom=True))
        self.assertEqual(info, {"base_sha": BASE, "head_sha": HEAD, "tested_sha": TESTED})
        self.assertEqual(tested_change(_log(PR_LINES), ATTEMPT_HEAD), info)

    def test_pull_request_without_timestamps(self):
        info = checkout_info("".join(line + "\n" for line in PR_LINES))
        self.assertEqual(info, {"base_sha": BASE, "head_sha": HEAD, "tested_sha": TESTED})

    def test_push(self):
        for timestamps in (True, False):
            log = _log(PUSH_LINES, timestamps=timestamps)
            self.assertEqual(checkout_info(log), {"base_sha": None, "head_sha": None, "tested_sha": TESTED})
            self.assertEqual(
                tested_change(log, ATTEMPT_HEAD),
                {"base_sha": None, "head_sha": ATTEMPT_HEAD, "tested_sha": TESTED},
            )

    def test_pull_request_without_lines(self):
        log = _log(["##[group]Run actions/checkout@v5", "Fetching the repository", "##[error]Process completed"])
        self.assertEqual(checkout_info(log), {"base_sha": None, "head_sha": None, "tested_sha": None})
        expected = {"base_sha": None, "head_sha": ATTEMPT_HEAD, "tested_sha": ATTEMPT_HEAD}
        self.assertEqual(tested_change(log, ATTEMPT_HEAD), expected)

    def test_push_without_lines_and_without_log(self):
        expected = {"base_sha": None, "head_sha": ATTEMPT_HEAD, "tested_sha": ATTEMPT_HEAD}
        self.assertEqual(tested_change(_log(PUSH_LINES[:3]), ATTEMPT_HEAD), expected)
        self.assertEqual(tested_change(None, ATTEMPT_HEAD), expected)

    def test_line_after_git_log_must_be_a_full_sha(self):
        log = _log(["[command]/usr/bin/git log -1 --format=%H", "fatal: not a git repository"])
        self.assertIsNone(checkout_info(log)["tested_sha"])

    def test_first_checkout_wins(self):
        other = "9" * 40
        lines = PR_LINES + ["[command]/usr/bin/git log -1 --format=%H", other]
        self.assertEqual(checkout_info(_log(lines))["tested_sha"], TESTED)

    def test_crlf_lines(self):
        log = _log(PR_LINES).replace(b"\n", b"\r\n")
        self.assertEqual(checkout_info(log), {"base_sha": BASE, "head_sha": HEAD, "tested_sha": TESTED})


if __name__ == "__main__":
    unittest.main()
