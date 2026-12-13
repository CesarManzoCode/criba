"""Synthetic history `fixtures/synthetic` (CONTRACT §15, D12)."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from criba.normalize import normalize

ROOT = Path(__file__).resolve().parent.parent
SYNTHETIC = ROOT / "fixtures" / "synthetic"
CATEGORIES = ("deterministic", "flaky", "ignored", "variant_only")


def files_of(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def key(identity: dict) -> tuple:
    return (identity["repo"], identity["unit"], identity["name"], identity["subtest"], identity["variant"])


class SyntheticTest(unittest.TestCase):
    def test_regenerating_gives_identical_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                [sys.executable, str(SYNTHETIC / "generate.py"), tmp],
                check=True,
                cwd=tmp,
                capture_output=True,
            )
            out = Path(tmp)
            self.assertEqual(files_of(out / "snapshot"), files_of(SYNTHETIC / "snapshot"))
            self.assertEqual((out / "seeded.json").read_bytes(), (SYNTHETIC / "seeded.json").read_bytes())

    def test_seeded_identities_are_in_results(self):
        seeded = json.loads((SYNTHETIC / "seeded.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(seeded), list(CATEGORIES))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "normalized"
            normalize(SYNTHETIC / "snapshot", out)
            results = {key(r) for r in read_jsonl(out / "results.jsonl")}
            jobs = read_jsonl(out / "jobs.jsonl")
        for category in CATEGORIES:
            self.assertTrue(seeded[category], category)
            for identity in seeded[category]:
                with self.subTest(category=category, identity=identity):
                    self.assertIn(key(identity), results)
        for repo in ("supabase/auth", "supabase/realtime"):
            flags = [set(j["flags"]) for j in jobs if j["repo"] == repo]
            with self.subTest(repo=repo):
                self.assertTrue(any("cancelled" in f for f in flags))
                self.assertTrue(any("mass_failure" in f for f in flags))
                self.assertTrue(any("carried_over" in f for f in flags))

    def test_categories_are_disjoint(self):
        seeded = json.loads((SYNTHETIC / "seeded.json").read_text(encoding="utf-8"))
        seen = set()
        for category in CATEGORIES:
            keys = [key(i) for i in seeded[category]]
            self.assertEqual(len(keys), len(set(keys)), category)
            self.assertFalse(seen & set(keys), category)
            seen |= set(keys)


if __name__ == "__main__":
    unittest.main()
