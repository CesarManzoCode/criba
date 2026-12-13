"""JSONL helpers of the snapshot module: streamed writing and shared values (CONTRACT §1, §3)."""

import tempfile
import unittest
from pathlib import Path

from criba import snapshot as snap

ROWS = [
    {"name": "TestApi", "repo": "supabase/auth", "run_id": 41605991585, "subtest": None, "unit": "internal/api"},
    {"name": "TestApi/case", "repo": "supabase/auth", "run_id": 41605991585, "subtest": "case", "unit": "internal/api"},
]


class JsonlTest(unittest.TestCase):
    def test_write_jsonl_is_dumps_json_per_row_from_a_generator(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sub" / "rows.jsonl"
            snap.write_jsonl(path, (dict(r) for r in ROWS))
            self.assertEqual(path.read_bytes(), "".join(snap.dumps_json(r) for r in ROWS).encode("utf-8"))
            self.assertEqual([p.name for p in path.parent.iterdir()], ["rows.jsonl"])

    def test_read_jsonl_gives_equal_rows_that_share_their_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rows.jsonl"
            snap.write_jsonl(path, ROWS)
            rows = snap.read_jsonl(path)
        self.assertEqual(rows, ROWS)
        self.assertIs(rows[0]["repo"], rows[1]["repo"])
        self.assertIs(rows[0]["run_id"], rows[1]["run_id"])
        self.assertIs(next(iter(rows[0])), next(iter(rows[1])))

    def test_interner_keeps_types_apart(self):
        intern = snap.interner()
        self.assertIs(intern(True), True)
        self.assertIs(type(intern(1)), int)
        self.assertEqual(snap.intern_row({"a": 1, "b": True, "c": None}, intern), {"a": 1, "b": True, "c": None})
        self.assertIs(snap.intern_row({"b": True}, intern)["b"], True)


if __name__ == "__main__":
    unittest.main()
