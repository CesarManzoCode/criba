"""No script of `verify/` imports criba (CONTRACT §2, D20)."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IMPORT = re.compile(r"^\s*(import\s+criba\b|from\s+criba\b)", re.MULTILINE)


class BoundariesTest(unittest.TestCase):
    def test_verify_never_imports_criba(self):
        scripts = sorted((ROOT / "verify").glob("*.py"))
        self.assertTrue(scripts)
        for path in scripts:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("import criba", text, path.name)
            self.assertNotIn("from criba", text, path.name)
            self.assertIsNone(IMPORT.search(text), path.name)


if __name__ == "__main__":
    unittest.main()
