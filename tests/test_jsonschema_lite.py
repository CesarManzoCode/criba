"""JSON Schema subset of C6 (`verify/jsonschema_lite.py`, CONTRACT §16)."""

import ast
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFY = ROOT / "verify"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"verify_{name}", VERIFY / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lite = _load("jsonschema_lite")


class KeywordTest(unittest.TestCase):
    def ok(self, schema, instance):
        lite.validate(schema, instance)

    def bad(self, schema, instance, path="/"):
        with self.assertRaises(lite.ValidationError) as cm:
            lite.validate(schema, instance)
        self.assertEqual(cm.exception.path, path)

    def test_type(self):
        self.ok({"type": "object"}, {})
        self.ok({"type": "array"}, [])
        self.ok({"type": "string"}, "x")
        self.ok({"type": "integer"}, 3)
        self.ok({"type": "number"}, 3.5)
        self.ok({"type": "boolean"}, False)
        self.ok({"type": "null"}, None)
        self.ok({"type": ["string", "null"]}, None)
        self.bad({"type": "integer"}, True)
        self.bad({"type": "integer"}, 3.5)
        self.bad({"type": "number"}, "3")
        self.bad({"type": "boolean"}, 0)
        self.bad({"type": "null"}, 0)
        self.bad({"type": ["string", "null"]}, 1)
        self.bad({"type": "object"}, [])

    def test_properties(self):
        schema = {"properties": {"a": {"type": "integer"}, "b": {"properties": {"c": {"type": "string"}}}}}
        self.ok(schema, {"a": 1, "b": {"c": "x"}})
        self.ok(schema, {})
        self.bad(schema, {"a": "1"}, "/a")
        self.bad(schema, {"b": {"c": 1}}, "/b/c")

    def test_required(self):
        schema = {"type": "object", "required": ["a", "b"]}
        self.ok(schema, {"a": 1, "b": None})
        self.bad(schema, {"a": 1})

    def test_items(self):
        schema = {"type": "array", "items": {"type": "integer"}}
        self.ok(schema, [1, 2])
        self.ok(schema, [])
        self.bad(schema, [1, "2"], "/1")
        self.bad({"items": {"properties": {"x/y": {"type": "string"}}}}, [{"x/y": 1}], "/0/x~1y")

    def test_enum(self):
        schema = {"enum": [1, 2, "a", None]}
        for value in (1, 2, "a", None):
            self.ok(schema, value)
        self.bad(schema, 3)
        self.bad(schema, True)
        self.bad({"enum": [False]}, 0)

    def test_const(self):
        self.ok({"const": "criba-flaky/1"}, "criba-flaky/1")
        self.ok({"const": {"a": [1]}}, {"a": [1]})
        self.bad({"const": "criba-flaky/1"}, "criba-flaky/2")
        self.bad({"const": 1}, True)
        self.bad({"const": {"a": [1]}}, {"a": [1], "b": 2})

    def test_minimum(self):
        self.ok({"minimum": 1}, 1)
        self.ok({"minimum": 1}, 2.5)
        self.ok({"minimum": 1}, "not a number")
        self.bad({"minimum": 1}, 0)
        self.bad({"minimum": 0}, -0.5)

    def test_min_items(self):
        self.ok({"minItems": 2}, [1, 2])
        self.ok({"minItems": 2}, "not an array")
        self.bad({"minItems": 2}, [1])
        self.bad({"minItems": 1}, [])

    def test_pattern(self):
        self.ok({"pattern": "^[0-9a-f]{40}$"}, "a" * 40)
        self.ok({"pattern": "b"}, "abc")
        self.ok({"pattern": "^x$"}, 5)
        self.bad({"pattern": "^[0-9a-f]{40}$"}, "A" * 40)
        self.bad({"pattern": "^[0-9a-f]{40}$"}, "a" * 41)

    def test_additional_properties(self):
        closed = {"type": "object", "properties": {"a": {}}, "additionalProperties": False}
        self.ok(closed, {"a": 1})
        self.bad(closed, {"a": 1, "z": 2}, "/z")
        typed = {"properties": {"a": {}}, "additionalProperties": {"type": "integer"}}
        self.ok(typed, {"a": "x", "b": 1})
        self.bad(typed, {"a": "x", "b": "y"}, "/b")
        self.ok({"properties": {"a": {}}}, {"a": 1, "b": 2})

    def test_unsupported_keyword_is_a_schema_error(self):
        with self.assertRaises(lite.SchemaError):
            lite.validate({"maxItems": 1}, [])
        with self.assertRaises(lite.SchemaError):
            lite.validate({"type": "date"}, "x")
        lite.validate({"$schema": "https://json-schema.org/draft/2020-12/schema", "title": "t", "description": "d"}, 1)


class FlakySchemaTest(unittest.TestCase):
    SCHEMA = ROOT / "schemas" / "flaky-report.schema.json"

    def report(self):
        return {
            "flaky": [
                {
                    "commits": 1,
                    "evidence": [
                        {
                            "kind": "rerun_pass",
                            "observations": [
                                {"inferred": False, "job_id": 201, "log_line": 3, "partition": None, "result": "fail", "retry_attempt": 1, "run_attempt": 1, "run_id": 20},
                                {"inferred": False, "job_id": 202, "log_line": 4, "partition": None, "result": "pass", "retry_attempt": 1, "run_attempt": 2, "run_id": 20},
                            ],
                            "repo": "supabase/auth",
                            "tested_sha": "a" * 40,
                            "variant": "postgres",
                        }
                    ],
                    "fail_count": 1,
                    "name": "TestToken",
                    "pass_count": 1,
                    "repo": "supabase/auth",
                    "subtest": None,
                    "unit": "internal/api",
                    "variant": "postgres",
                }
            ],
            "format": "criba-flaky/1",
            "params": {"mass_failure_threshold": 20, "min_distinct_commits": 1},
            "snapshot_sha256": "f" * 64,
        }

    def test_every_object_is_closed(self):
        schema = json.loads(self.SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(schema["$schema"], "https://json-schema.org/draft/2020-12/schema")

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "object":
                    self.assertIs(node.get("additionalProperties"), False)
                    self.assertEqual(sorted(node["required"]), sorted(node["properties"]))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(schema)

    def test_report_validates_and_mutations_fail(self):
        schema = json.loads(self.SCHEMA.read_text(encoding="utf-8"))
        lite.validate(schema, self.report())
        cases = [
            (lambda r: r.update(extra=1), "/extra"),
            (lambda r: r.pop("params"), "/"),
            (lambda r: r.update(format="criba-flaky/2"), "/format"),
            (lambda r: r["flaky"][0]["evidence"][0].update(kind="other"), "/flaky/0/evidence/0/kind"),
            (lambda r: r["flaky"][0]["evidence"][0].update(tested_sha="abc"), "/flaky/0/evidence/0/tested_sha"),
            (lambda r: r["flaky"][0]["evidence"][0]["observations"].pop(), "/flaky/0/evidence/0/observations"),
            (lambda r: r["flaky"][0].update(evidence=[]), "/flaky/0/evidence"),
        ]
        for mutate, path in cases:
            report = self.report()
            mutate(report)
            with self.subTest(path=path), self.assertRaises(lite.ValidationError) as cm:
                lite.validate(schema, report)
            self.assertEqual(cm.exception.path, path)

    def test_validate_schema_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "good.json", Path(tmp) / "bad.json"
            good.write_text(json.dumps(self.report()), encoding="utf-8")
            report = self.report()
            report["flaky"][0]["fail_count"] = "1"
            bad.write_text(json.dumps(report), encoding="utf-8")
            script = [sys.executable, str(VERIFY / "validate_schema.py"), str(self.SCHEMA)]
            ok = subprocess.run(script + [str(good)], capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
            fail = subprocess.run(script + [str(bad)], capture_output=True, text=True)
            self.assertEqual(fail.returncode, 1)
            self.assertIn("/flaky/0/fail_count", fail.stdout)


class VerifyIndependenceTest(unittest.TestCase):
    def test_verify_never_imports_criba(self):
        for path in sorted(VERIFY.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                for name in names:
                    with self.subTest(file=path.name):
                        self.assertNotEqual(name.split(".")[0], "criba")


if __name__ == "__main__":
    unittest.main()
