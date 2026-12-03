"""Versioned real snapshot `snapshots/real` (CONTRACT §5.4, D4, D5)."""

import hashlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "snapshots" / "real"
MAX_BYTES = 30 * 1024 * 1024

WINDOWS = {
    "supabase/auth": ("2026-11-02T00:00:00Z", "2026-11-30T00:00:00Z"),
    "supabase/realtime": ("2026-11-23T00:00:00Z", "2026-11-30T00:00:00Z"),
}


def load_manifest() -> dict:
    return json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))


class RealSnapshotTest(unittest.TestCase):
    def test_objects_match_manifest(self):
        manifest = load_manifest()
        self.assertEqual(manifest["format"], "criba-snapshot/1")
        self.assertTrue(manifest["objects"])
        for obj in manifest["objects"]:
            path = ROOT / obj["key"]
            with self.subTest(key=obj["key"]):
                self.assertTrue(path.is_file())
                data = path.read_bytes()
                self.assertEqual(len(data), obj["bytes"])
                self.assertEqual(hashlib.sha256(data).hexdigest(), obj["sha256"])

    def test_windows_are_the_contract_ones(self):
        repos = {r["name"]: (r["since"], r["until"]) for r in load_manifest()["repos"]}
        self.assertEqual(repos, WINDOWS)

    def test_size_at_most_30_mib(self):
        total = sum(p.stat().st_size for p in ROOT.rglob("*") if p.is_file())
        self.assertLessEqual(total, MAX_BYTES)

    def test_each_repo_has_a_rerun_attempt(self):
        reruns = {name: 0 for name in WINDOWS}
        for obj in load_manifest()["objects"]:
            if obj["kind"] != "run":
                continue
            run = json.loads((ROOT / obj["key"]).read_text(encoding="utf-8"))
            if run["run_attempt"] > 1:
                reruns[obj["repo"]] += 1
        for name, count in reruns.items():
            with self.subTest(repo=name):
                self.assertGreater(count, 0)


if __name__ == "__main__":
    unittest.main()
