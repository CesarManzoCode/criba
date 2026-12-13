"""Reduced snapshot written by `freeze` (CONTRACT §5.4)."""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.freeze import freeze, reduce_log

REPO = "supabase/auth"
SLUG = "supabase__auth"
TS = b"2026-11-14T10:00:00.1234567Z "
SHA = b"3f1c2a9d8e7b6a5f4e3d2c1b0a9f8e7d6c5b4a39"

JOB = {
    "completed_at": "2026-11-14T10:05:00Z",
    "conclusion": "failure",
    "id": 10,
    "name": "Test / Postgres",
    "started_at": "2026-11-14T10:00:00Z",
    "status": "completed",
    "steps": [{"conclusion": "failure", "name": "Run make test", "number": 4, "status": "completed"}],
}

# (kept, line content without timestamp)
GO_LOG = [
    (True, b"##[group]Run actions/checkout@v5"),
    (False, b"Syncing repository: supabase/auth"),
    (True, b"HEAD is now at 3f1c2a9 Merge c1652fc0b1a2c3d4e5f60718293a4b5c6d7e8f90 into 52e120c9f8e7d6c5b4a3928170f6e5d4c3b2a190"),
    (True, b"[command]/usr/bin/git log -1 --format=%H"),
    (True, SHA),
    (False, b"##[endgroup]"),
    (True, b"##[group]Run make test"),
    (False, b"=== RUN   TestWatchNotify"),
    (False, b"=== RUN   TestWatchNotify/EndToEnd"),
    (True, b"    --- FAIL: TestWatchNotify/EndToEnd (0.03s)"),
    (False, b"        reloader_test.go:42: timeout \xff\xfe"),
    (True, b"--- FAIL: TestWatchNotify (0.03s)"),
    (True, b"--- PASS: TestParse (0.00s)"),
    (True, b"--- SKIP: TestSlow (0.00s)"),
    (True, b"FAIL"),
    (True, b"FAIL\tgithub.com/supabase/auth/internal/reloader\t11.778s"),
    (True, b"ok  \tgithub.com/supabase/auth/internal/conf\t0.512s"),
    (False, b"okay, moving on"),
    (True, b"?   \tgithub.com/supabase/auth/cmd\t[no test files]"),
    (True, b"PASS"),
    (True, b"panic: runtime error: invalid memory address"),
    (False, b"goroutine 1 [running]:"),
    (True, b"##[warning]Unexpected input"),
    (True, b"##[error]Process completed with exit code 1."),
    (False, b"Post job cleanup."),
]

EXUNIT_LOG = [
    (True, b"Running ExUnit with seed: 123, max_cases: 8"),
    (False, b"......................"),
    (True, b"  1) test broadcasts (Realtime.FooTest)"),
    (True, b"     test/realtime/foo_test.exs:10"),
    (True, b"     Assertion with == failed"),
    (False, b"     code:  assert 1 == 2"),
    (True, b"  2) test params (Realtime.BarTest)"),
    (True, b"     Parameters: %{mode: :a}"),
    (True, b"     test/realtime/bar_test.exs:5"),
    (False, b"     stacktrace:"),
    (True, b"Finished in 12.3 seconds (4.5s async, 7.8s sync)"),
    (True, b"1 doctest, 120 tests, 2 failures (3 excluded)"),
    (True, b"==> retrying only the failed tests"),
    (True, b"There are no tests to run"),
    (True, b"Retry passed"),
    (True, b"Retry also failed"),
    (True, b"Retry selected no tests"),
    (False, b"Cleaning up orphan processes"),
]


def _log(lines, bom=False, final_newline=True):
    raw = [TS + content + b"\n" for _, content in lines]
    if bom:
        raw[0] = b"\xef\xbb\xbf" + raw[0]
    if not final_newline:
        raw[-1] = raw[-1][:-1]
    expected = b"".join(line for line, (kept, _) in zip(raw, lines) if kept)
    return b"".join(raw), expected


class ReduceLogTest(unittest.TestCase):
    def test_go_lines_kept_in_order(self):
        text, expected = _log(GO_LOG, bom=True)
        self.assertEqual(reduce_log(text), expected)

    def test_exunit_lines_kept_in_order(self):
        text, expected = _log(EXUNIT_LOG)
        self.assertEqual(reduce_log(text), expected)

    def test_without_timestamps_and_crlf(self):
        text = b"".join(c + b"\r\n" for _, c in GO_LOG)
        expected = b"".join(c + b"\r\n" for kept, c in GO_LOG if kept)
        self.assertEqual(reduce_log(text), expected)

    def test_last_line_without_newline(self):
        lines = GO_LOG[:-1]  # ends with a kept line
        text, expected = _log(lines, final_newline=False)
        self.assertFalse(text.endswith(b"\n"))
        self.assertEqual(reduce_log(text), expected)

    def test_idempotent(self):
        text, _ = _log(GO_LOG + EXUNIT_LOG)
        once = reduce_log(text)
        self.assertEqual(reduce_log(once), once)


class FreezeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.src = Path(self.tmp.name) / "full"
        self.out = Path(self.tmp.name) / "slim"
        store = snap.Snapshot(self.src)
        store.set_repo(REPO, "2026-11-02T00:00:00Z", "2026-11-30T00:00:00Z", "a" * 40)
        store.put_json(snap.run_key(SLUG, 1, 1), REPO, "https://api.github.com/r/1", {"id": 1})
        store.put_json(snap.jobs_key(SLUG, 1, 1), REPO, "https://api.github.com/j/1", {"jobs": [JOB], "total_count": 1})
        store.put_json(snap.changes_key(SLUG, SHA.decode()), REPO, "https://api.github.com/c", {"files": []})
        store.put_json(snap.tree_key(SLUG, "a" * 40), REPO, "https://api.github.com/t", {"files": ["go.mod"]})
        self.go_text, self.go_expected = _log(GO_LOG)
        self.ex_text, self.ex_expected = _log(EXUNIT_LOG)
        store.put_log(snap.log_key(SLUG, 10), REPO, "https://api.github.com/l/10", self.go_text)
        store.put_log(snap.log_key(SLUG, 11), REPO, "https://api.github.com/l/11", self.ex_text)
        store.save(finished_download=True)
        self.source_manifest = json.loads((self.src / snap.MANIFEST).read_text(encoding="utf-8"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_and_objects(self):
        manifest = freeze(self.src, self.out)
        on_disk = json.loads((self.out / snap.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(manifest, on_disk)
        self.assertEqual(on_disk["format"], snap.FORMAT)
        self.assertEqual(on_disk["repos"], self.source_manifest["repos"])
        self.assertEqual(on_disk["last_download"], self.source_manifest["last_download"])
        source = {o["key"]: o for o in self.source_manifest["objects"]}
        frozen = {o["key"]: o for o in on_disk["objects"]}
        self.assertEqual(sorted(frozen), sorted(source))
        self.assertEqual([o["key"] for o in on_disk["objects"]], sorted(frozen))
        for key, entry in frozen.items():
            data = (self.out / entry["path"]).read_bytes()
            self.assertEqual(entry["sha256"], hashlib.sha256(data).hexdigest(), key)
            self.assertEqual(entry["bytes"], len(data), key)
            if entry["kind"] not in ("log", "jobs"):
                self.assertEqual(entry, source[key])
                self.assertNotIn("source_sha256", entry)
                self.assertEqual(data, (self.src / key).read_bytes())
                continue
            self.assertIs(entry["slim"], True)
            self.assertEqual(entry["source_sha256"], source[key]["sha256"])
            for field in ("key", "kind", "path", "repo", "source"):
                self.assertEqual(entry[field], source[key][field])

    def test_logs_keep_matching_lines(self):
        freeze(self.src, self.out)
        store = snap.Snapshot(self.out)
        self.assertEqual(store.read_log(snap.log_key(SLUG, 10)), self.go_expected)
        self.assertEqual(store.read_log(snap.log_key(SLUG, 11)), self.ex_expected)

    def test_jobs_lose_steps_only(self):
        freeze(self.src, self.out)
        job = {k: v for k, v in JOB.items() if k != "steps"}
        self.assertEqual(snap.Snapshot(self.out).read_json(snap.jobs_key(SLUG, 1, 1)), {"jobs": [job], "total_count": 1})

    def test_deterministic(self):
        freeze(self.src, self.out)
        other = Path(self.tmp.name) / "slim2"
        freeze(self.src, other)
        for path in sorted(p.relative_to(self.out) for p in self.out.rglob("*") if p.is_file()):
            self.assertEqual((self.out / path).read_bytes(), (other / path).read_bytes(), path)

    def test_freezing_a_frozen_snapshot_copies_it(self):
        first = freeze(self.src, self.out)
        again = Path(self.tmp.name) / "slim2"
        second = freeze(self.out, again)
        self.assertEqual(second["objects"], first["objects"])

    def test_refuses_existing_snapshot(self):
        freeze(self.src, self.out)
        with self.assertRaises(snap.SnapshotError):
            freeze(self.src, self.out)
        with self.assertRaises(snap.SnapshotError):
            freeze(self.src, self.src)

    def test_cli(self):
        stdout, stderr = io.StringIO(), io.StringIO()
        code = cli.main(["freeze", "--from", str(self.src), "--out", str(self.out)], env={}, stdout=stdout, stderr=stderr)
        self.assertEqual(code, 0, stderr.getvalue())
        self.assertEqual(json.loads(stdout.getvalue()), {"objects": 6, "slim": 3})
        code = cli.main(["freeze", "--from", str(self.src), "--out", str(self.out)], env={}, stdout=io.StringIO(), stderr=stderr)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
