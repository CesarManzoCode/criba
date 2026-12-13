#!/usr/bin/env python3
"""C5: the detector marks exactly the seeded flaky set (CONTRACT §15, §16).

Usage: check_seeded.py [DIR]   (DIR defaults to fixtures/synthetic)

Runs `python3 -m criba normalize` and `detect` as subprocesses on
`DIR/snapshot` in a temporary directory and compares the identities
`(repo, unit, name, subtest, variant)` of `flaky` in the report with
`flaky` of `DIR/seeded.json`. Exits with 0 if both sets are identical, or
with 1 listing the identities that are extra and the ones that are missing.

It never imports criba: it runs it as a subprocess from the repository root.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def identity(entry: dict) -> tuple:
    return (entry["repo"], entry["unit"], entry["name"], entry["subtest"], entry["variant"])


def show(key: tuple) -> str:
    repo, unit, name, subtest, variant = key
    return json.dumps({"name": name, "repo": repo, "subtest": subtest, "unit": unit, "variant": variant}, sort_keys=True, ensure_ascii=False)


def _order(key: tuple) -> tuple:
    return tuple((v is not None, v or "") for v in key)


def run(cmd: list[str]) -> str | None:
    proc = subprocess.run([sys.executable, "-m", "criba", *cmd], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        return f"criba {cmd[0]} exited with {proc.returncode}: {proc.stderr.strip()}"
    return None


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: check_seeded.py [DIR]", file=sys.stderr)
        return 2
    directory = (Path(argv[0]) if argv else ROOT / "fixtures" / "synthetic").resolve()
    try:
        seeded = json.loads((directory / "seeded.json").read_text(encoding="utf-8"))
        want = {identity(e) for e in seeded["flaky"]}
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
        print(f"FAIL: cannot read seeded.json: {e}")
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        error = run(["normalize", "--snapshot", str(directory / "snapshot"), "--out", str(out)])
        if error is None:
            error = run(["detect", "--normalized", str(out / "normalized"), "--out", str(out / "flaky-report.json")])
        if error is not None:
            print(f"FAIL: {error}")
            return 1
        try:
            report = json.loads((out / "flaky-report.json").read_text(encoding="utf-8"))
            got = {identity(e) for e in report["flaky"]}
        except (OSError, json.JSONDecodeError, KeyError, TypeError) as e:
            print(f"FAIL: cannot read flaky-report.json: {e}")
            return 1
    extra, missing = sorted(got - want, key=_order), sorted(want - got, key=_order)
    if extra or missing:
        print(f"FAIL: marked set differs from seeded.json ({len(extra)} extra, {len(missing)} missing)")
        for key in extra:
            print(f"extra   {show(key)}")
        for key in missing:
            print(f"missing {show(key)}")
        return 1
    print(f"OK: {len(got)} flaky identities, identical to seeded.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
