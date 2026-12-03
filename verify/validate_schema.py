#!/usr/bin/env python3
"""C6: validate a JSON file against a schema (CONTRACT §16).

Usage: validate_schema.py <schema> <json>

Uses `jsonschema_lite.py` (the JSON Schema 2020-12 subset of C6). Exits with
0 if the file validates, or with 1 printing the JSON pointer of the first
error (also when a file cannot be read or the schema leaves the subset).

It never imports criba.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jsonschema_lite  # noqa: E402


def _load(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: validate_schema.py <schema> <json>", file=sys.stderr)
        return 2
    try:
        schema, instance = _load(argv[0]), _load(argv[1])
    except (OSError, json.JSONDecodeError) as e:
        print(f"FAIL: cannot read: {e}")
        return 1
    try:
        jsonschema_lite.validate(schema, instance)
    except jsonschema_lite.SchemaError as e:
        print(f"FAIL: schema {argv[0]}: {e}")
        return 1
    except jsonschema_lite.ValidationError as e:
        print(f"FAIL: {e.path}: {e.message}")
        return 1
    print(f"OK: {Path(argv[1]).name} validates against {Path(argv[0]).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
