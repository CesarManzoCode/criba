"""Test selection, `select` subcommand and C9 verifier (CONTRACT §12, §16)."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.config import load_config
from criba.download import parse_time
from criba.select import Past, PastJob, SelectError, glob_regex, select, select_change
from tests.test_detect import AUTH, MANIFEST_SHA, RT, job, result

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "verify" / "check_selection.py"

GO_TREE = {
    "committed_at": "2026-11-01T00:00:00Z",
    "ex_defs": {},
    "ex_refs": {},
    "files": [
        "README.md",
        "cmd/main.go",
        "internal/api/api.go",
        "internal/api/api_test.go",
        "internal/models/models.go",
        "internal/models/models_test.go",
        "internal/storage/db.go",
        "internal/storage/db_test.go",
        "internal/utilities/util.go",
        "internal/utilities/util_test.go",
    ],
    "go_imports": {
        "cmd": ["internal/api"],
        "internal/api": ["internal/models", "internal/utilities"],
        "internal/models": ["internal/storage"],
        "internal/storage": [],
        "internal/utilities": [],
    },
    "ref_sha": "0" * 40,
}
GO_UNITS = ["internal/api", "internal/models", "internal/storage", "internal/utilities"]

RT_TREE = {
    "committed_at": "2026-11-01T00:00:00Z",
    "ex_defs": {
        "lib/realtime/api.ex": ["Realtime.Api"],
        "lib/realtime/tenants.ex": ["Realtime.Tenants", "Realtime.Tenants.Cache"],
    },
    "ex_refs": {
        "test/realtime/api_test.exs": ["Realtime.Api"],
        "test/realtime/tenants_test.exs": ["Realtime.Tenants"],
        "test/realtime_web/channel_test.exs": ["Ecto.Changeset", "Realtime.Tenants.Cache"],
    },
    "files": [
        "README.md",
        "lib/realtime/api.ex",
        "lib/realtime/tenants.ex",
        "test/realtime/api_test.exs",
        "test/realtime/tenants_test.exs",
        "test/realtime_web/channel_test.exs",
        "test/support/helpers.ex",
    ],
    "go_imports": {},
    "ref_sha": "0" * 40,
}
RT_UNITS = ["test/realtime/api_test.exs", "test/realtime/tenants_test.exs", "test/realtime_web/channel_test.exs"]


def sha(c: str) -> str:
    return c * 40


def change(repo, tested_sha, t, files, truncated=False, base_sha=None):
    entries = []
    for f in files:
        name, status = f if isinstance(f, tuple) else (f, "modified")
        entries.append({"filename": name, "previous_filename": None, "status": status})
    return {
        "base_sha": base_sha,
        "event": "pull_request" if base_sha else "push",
        "files": sorted(entries, key=lambda e: e["filename"]),
        "files_truncated": truncated,
        "head_sha": tested_sha,
        "repo": repo,
        "run_ids": [1],
        "t": t,
        "tested_sha": tested_sha,
    }


def done(j: dict, completed_at: str) -> dict:
    return dict(j, completed_at=completed_at)


def write_model(directory: Path, changes, jobs=(), results=()) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    changes = sorted(changes, key=lambda c: (parse_time(c["t"]), c["repo"], c["tested_sha"]))
    (directory / "changes.jsonl").write_text("".join(snap.dumps_json(c) for c in changes), encoding="utf-8")
    (directory / "jobs.jsonl").write_text("".join(snap.dumps_json(j) for j in jobs), encoding="utf-8")
    (directory / "results.jsonl").write_text("".join(snap.dumps_json(r) for r in results), encoding="utf-8")
    snap.write_json(directory / "tree.json", {AUTH: GO_TREE, RT: RT_TREE})
    snap.write_json(directory / "snapshot.json", {"manifest_sha256": MANIFEST_SHA})
    return directory


def by_sha(rows: list[dict]) -> dict[str, dict]:
    return {r["tested_sha"]: r for r in rows}


def reasons(row: dict) -> dict[str, list[str]]:
    return {s["unit"]: s["reasons"] for s in row["selected"]}


class GlobTest(unittest.TestCase):
    def test_globs(self):
        self.assertTrue(glob_regex("**/*.sql").match("a.sql"))
        self.assertTrue(glob_regex("**/*.sql").match("migrations/x/y.sql"))
        self.assertTrue(glob_regex(".github/**").match(".github/workflows/test.yml"))
        self.assertFalse(glob_regex(".github/**").match("x/.github/a.yml"))
        self.assertTrue(glob_regex("docker-compose*.yml").match("docker-compose.dev.yml"))
        self.assertFalse(glob_regex("docker-compose*.yml").match("deploy/docker-compose.yml"))
        self.assertTrue(glob_regex("test/**/*_test.exs").match("test/a_test.exs"))
        self.assertFalse(glob_regex("test/**/*_test.exs").match("test/support/helpers.ex"))


class SelectTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_select(self, changes, jobs=(), results=()):
        return by_sha(select(write_model(self.tmp / "normalized", changes, jobs, results), load_config()))

    def test_go_transitive_dependents(self):
        rows = self.run_select([change(AUTH, sha("1"), "2026-11-03T10:00:00Z", ["internal/storage/db.go"])])
        row = rows[sha("1")]
        self.assertEqual(row["universe"], GO_UNITS)
        self.assertFalse(row["run_all"])
        self.assertEqual(
            reasons(row),
            {
                "internal/api": ["imports:internal/storage"],
                "internal/models": ["imports:internal/storage"],
                "internal/storage": ["changed_package"],
            },
        )

    def test_go_test_file_selects_only_its_package(self):
        rows = self.run_select([change(AUTH, sha("1"), "2026-11-03T10:00:00Z", ["internal/storage/db_test.go"])])
        self.assertEqual(reasons(rows[sha("1")]), {"internal/storage": ["changed_package"]})

    def test_exunit_mirror_references_and_new_test_file(self):
        rows = self.run_select(
            [
                change(
                    RT,
                    sha("2"),
                    "2026-11-24T10:00:00Z",
                    ["lib/realtime/tenants.ex", ("test/realtime/new_test.exs", "added")],
                )
            ]
        )
        row = rows[sha("2")]
        self.assertEqual(row["universe"], sorted(RT_UNITS + ["test/realtime/new_test.exs"]))
        self.assertEqual(
            reasons(row),
            {
                "test/realtime/new_test.exs": ["changed_test_file"],
                "test/realtime/tenants_test.exs": ["mirror:lib/realtime/tenants.ex", "references:Realtime.Tenants"],
                "test/realtime_web/channel_test.exs": ["references:Realtime.Tenants.Cache"],
            },
        )

    def test_run_all_by_glob(self):
        rows = self.run_select(
            [
                change(AUTH, sha("3"), "2026-11-03T10:00:00Z", ["README.md", "go.sum"]),
                change(RT, sha("4"), "2026-11-24T10:00:00Z", ["test/support/helpers.ex"]),
            ]
        )
        auth = rows[sha("3")]
        self.assertTrue(auth["run_all"])
        self.assertEqual(reasons(auth), {u: ["run_all:go.sum"] for u in GO_UNITS})
        rt = rows[sha("4")]
        self.assertTrue(rt["run_all"])
        self.assertEqual(reasons(rt), {u: ["run_all:test/support/**"] for u in RT_UNITS})

    def test_run_all_by_files_truncated(self):
        rows = self.run_select([change(AUTH, sha("5"), "2026-11-03T10:00:00Z", [], truncated=True)])
        row = rows[sha("5")]
        self.assertTrue(row["run_all"])
        self.assertEqual(reasons(row), {u: ["run_all:files_truncated"] for u in GO_UNITS})

    def test_documentation_selects_nothing(self):
        rows = self.run_select([change(AUTH, sha("6"), "2026-11-03T10:00:00Z", ["README.md", "docs/guide.md"])])
        row = rows[sha("6")]
        self.assertEqual(row["selected"], [])
        self.assertFalse(row["run_all"])
        self.assertEqual(row["universe"], GO_UNITS)

    def test_cofailure_uses_only_failures_before_t(self):
        shared = "internal/api/api.go"
        a, b, c, d = sha("a"), sha("b"), sha("c"), sha("d")
        ja = done(job(AUTH, 1, 1, 11, "postgres", a), "2026-11-03T11:00:00Z")
        ja2 = done(job(AUTH, 1, 1, 12, "postgres", a), "2026-11-03T11:00:00Z")
        ja3 = done(job(AUTH, 1, 2, 13, "postgres", a), "2026-11-03T11:30:00Z")
        jb = done(job(AUTH, 2, 1, 21, "postgres", b), "2026-11-03T15:00:00Z")
        results = [
            result(ja, "TestHook", "fail", 1, unit="internal/hooks"),
            # Fails and passes in the same commit and variant: not a failure.
            result(ja2, "TestSMS", "fail", 1, unit="internal/sms"),
            result(ja3, "TestSMS", "pass", 1, unit="internal/sms"),
            result(jb, "TestMail", "fail", 1, unit="internal/mailer"),
        ]
        changes = [
            change(AUTH, a, "2026-11-03T10:00:00Z", [shared]),
            change(AUTH, b, "2026-11-03T12:00:00Z", [shared]),
            change(AUTH, c, "2026-11-03T14:00:00Z", [shared]),
            change(AUTH, d, "2026-11-03T16:00:00Z", [shared, "README.md"]),
        ]
        rows = self.run_select(changes, [ja, ja2, ja3, jb], results)

        at_c = rows[c]
        self.assertIn("internal/hooks", at_c["universe"])
        self.assertIn("internal/sms", at_c["universe"])
        self.assertNotIn("internal/mailer", at_c["universe"])
        self.assertEqual(
            reasons(at_c),
            {"internal/api": ["changed_package"], "internal/hooks": [f"cofailure:{shared}"]},
        )

        at_d = reasons(rows[d])
        self.assertEqual(at_d["internal/mailer"], [f"cofailure:{shared}"])
        self.assertEqual(at_d["internal/hooks"], [f"cofailure:{shared}"])
        self.assertNotIn("internal/sms", at_d)

        # The first change has no finished job before it.
        self.assertEqual(reasons(rows[a]), {"internal/api": ["changed_package"]})

    def test_passes_inferred_from_a_later_job_are_not_seen(self):
        # Normalization infers passes in an ExUnit job from a failing job of
        # the same commit, variant and partition, whenever that job ran. A
        # later failing job must not lend its unit or its pass to the past.
        a, c, d = sha("a"), sha("c"), sha("d")
        x, y = "Realtime.NewTest test x", "Realtime.OtherTest test y"
        new_unit, other_unit = "test/realtime/new_test.exs", "test/realtime/other_test.exs"
        j1 = done(job(RT, 1, 1, 11, "pg15", a, partition=1), "2026-11-03T11:00:00Z")
        k_other = done(job(RT, 1, 1, 12, "pg15", a, partition=2), "2026-11-03T11:00:00Z")
        k_late = done(job(RT, 2, 1, 21, "pg15", a, partition=1), "2026-11-03T13:00:00Z")
        results = [
            result(j1, x, "pass", 7, unit=new_unit, inferred=True),
            result(j1, y, "pass", 7, unit=other_unit, inferred=True),
            result(k_other, x, "fail", 3, unit=new_unit),
            result(k_late, x, "fail", 3, unit=new_unit),
            result(k_late, y, "fail", 4, unit=other_unit),
        ]
        changes = [
            change(RT, a, "2026-11-03T10:00:00Z", ["README.md"]),
            change(RT, c, "2026-11-03T12:00:00Z", ["README.md"]),
            change(RT, d, "2026-11-03T14:00:00Z", ["README.md"]),
        ]
        rows = self.run_select(changes, [j1, k_other, k_late], results)

        at_c = rows[c]
        # `other_test.exs` is only known through the job finished at 13:00.
        self.assertNotIn(other_unit, at_c["universe"])
        # Before 13:00 no job of partition 1 fails x, so the pass inferred in
        # j1 does not count and x is a failure of change a.
        self.assertEqual(reasons(at_c), {new_unit: ["cofailure:README.md"]})

        at_d = rows[d]
        self.assertIn(other_unit, at_d["universe"])
        # Now the job of partition 1 that fails x and y finished: j1's
        # inferred passes count and neither is a failure of change a.
        self.assertEqual(reasons(at_d), {})

    def test_files_of_an_unverified_base_count_as_changed(self):
        base, other = sha("b"), sha("o")
        jb = done(job(AUTH, 1, 1, 11, "postgres", base), "2026-11-03T11:00:00Z")
        jo = done(job(AUTH, 2, 1, 21, "orioledb", other), "2026-11-03T11:30:00Z")
        jb2 = done(job(AUTH, 1, 1, 12, "orioledb", base), "2026-11-03T12:30:00Z")
        changes = [
            change(AUTH, base, "2026-11-03T10:00:00Z", ["internal/models/models.go", "internal/storage/new_test.go"]),
            change(AUTH, other, "2026-11-03T10:30:00Z", ["README.md"]),
            # Nothing of the base finished.
            change(AUTH, sha("1"), "2026-11-03T10:05:00Z", ["CHANGELOG.md"], base_sha=base),
            # The base finished in postgres, but orioledb is known and missing.
            change(AUTH, sha("2"), "2026-11-03T12:00:00Z", ["CHANGELOG.md"], base_sha=base),
            # Verified in every (variant, partition) seen: nothing inherited.
            change(AUTH, sha("3"), "2026-11-03T13:00:00Z", ["CHANGELOG.md"], base_sha=base),
        ]
        rows = self.run_select(changes, [jb, jo, jb2])
        inherited = {
            "internal/api": ["base:imports:internal/models"],
            "internal/models": ["base:changed_package"],
            "internal/storage": ["base:changed_package"],
        }
        self.assertEqual(reasons(rows[sha("1")]), inherited)
        self.assertIn("internal/storage", rows[sha("1")]["universe"])
        self.assertEqual(reasons(rows[sha("2")]), inherited)
        self.assertEqual(reasons(rows[sha("3")]), {})

    def test_unverified_base_run_all_and_unknown_base(self):
        base = sha("b")
        changes = [
            change(AUTH, base, "2026-11-03T10:00:00Z", ["go.mod"]),
            change(AUTH, sha("1"), "2026-11-03T10:05:00Z", ["CHANGELOG.md"], base_sha=base),
            # A base that is not an earlier change gives nothing.
            change(AUTH, sha("2"), "2026-11-03T10:06:00Z", ["CHANGELOG.md"], base_sha=sha("9")),
        ]
        rows = self.run_select(changes)
        self.assertTrue(rows[sha("1")]["run_all"])
        self.assertEqual(reasons(rows[sha("1")]), {u: ["base:run_all:go.mod"] for u in GO_UNITS})
        self.assertEqual(reasons(rows[sha("2")]), {})

    def test_failures_of_the_base_before_t_are_selected(self):
        base = sha("b")
        jb = done(job(AUTH, 1, 1, 11, "postgres", base), "2026-11-03T11:00:00Z")
        jb2 = done(job(AUTH, 1, 2, 12, "postgres", base), "2026-11-03T13:30:00Z")
        results = [
            result(jb, "TestHook", "fail", 1, unit="internal/hooks"),
            result(jb, "TestSMS", "fail", 2, unit="internal/sms"),
            result(jb2, "TestSMS", "pass", 2, unit="internal/sms"),
        ]
        changes = [
            change(AUTH, base, "2026-11-03T10:00:00Z", ["README.md"]),
            change(AUTH, sha("1"), "2026-11-03T12:00:00Z", ["CHANGELOG.md"], base_sha=base),
            change(AUTH, sha("2"), "2026-11-03T14:00:00Z", ["CHANGELOG.md"], base_sha=base),
        ]
        rows = self.run_select(changes, [jb, jb2], results)
        self.assertEqual(
            reasons(rows[sha("1")]),
            {"internal/hooks": [f"base_failure:{base}"], "internal/sms": [f"base_failure:{base}"]},
        )
        # TestSMS passed in the base at 13:30: it is no longer a failure.
        self.assertEqual(reasons(rows[sha("2")]), {"internal/hooks": [f"base_failure:{base}"]})

    def test_select_change_refuses_the_future(self):
        cfg = load_config()[AUTH]
        t = parse_time("2026-11-03T10:00:00Z")
        c = change(AUTH, sha("1"), "2026-11-03T10:00:00Z", ["internal/api/api.go"])
        late = PastJob(completed_at=t, units=frozenset({"internal/api"}), fails=frozenset(), passes=frozenset())
        with self.assertRaises(SelectError):
            select_change(c, t, cfg, GO_TREE, Past(jobs=(late,), changes=()))
        later = change(AUTH, sha("2"), "2026-11-03T11:00:00Z", ["internal/api/api.go"])
        with self.assertRaises(SelectError):
            select_change(c, t, cfg, GO_TREE, Past(jobs=(), changes=(later,)))

    def test_cli_is_deterministic(self):
        model = write_model(
            self.tmp / "out" / "normalized",
            [
                change(AUTH, sha("1"), "2026-11-03T10:00:00Z", ["internal/storage/db.go"]),
                change(RT, sha("2"), "2026-11-24T10:00:00Z", ["lib/realtime/api.ex"]),
            ],
        )
        outputs = []
        for name in ("one.jsonl", "two.jsonl"):
            stdout, stderr = io.StringIO(), io.StringIO()
            code = cli.main(["select", "--normalized", str(model.parent), "--out", str(self.tmp / name)], stdout=stdout, stderr=stderr)
            self.assertEqual(code, 0, stderr.getvalue())
            self.assertEqual(json.loads(stdout.getvalue()), {"changes": 2})
            outputs.append((self.tmp / name).read_bytes())
        self.assertEqual(outputs[0], outputs[1])
        lines = [json.loads(line) for line in outputs[0].decode("utf-8").splitlines()]
        self.assertEqual([r["tested_sha"] for r in lines], [sha("1"), sha("2")])


class CheckSelectionTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        shared = "internal/api/api.go"
        ja = done(job(AUTH, 1, 1, 11, "postgres", sha("a")), "2026-11-03T11:00:00Z")
        self.model = write_model(
            self.tmp / "normalized",
            [
                change(AUTH, sha("a"), "2026-11-03T10:00:00Z", [shared]),
                change(AUTH, sha("c"), "2026-11-03T14:00:00Z", [shared, "internal/storage/db.go"]),
                change(AUTH, sha("e"), "2026-11-03T15:00:00Z", ["go.mod"]),
                change(RT, sha("2"), "2026-11-24T10:00:00Z", ["lib/realtime/tenants.ex", ("test/realtime/new_test.exs", "added")]),
                # Pull requests on base a: unverified at 10:30, verified at 12:00.
                change(AUTH, sha("p"), "2026-11-03T10:30:00Z", ["CHANGELOG.md"], base_sha=sha("a")),
                change(AUTH, sha("q"), "2026-11-03T12:00:00Z", ["CHANGELOG.md"], base_sha=sha("a")),
            ],
            [ja],
            [result(ja, "TestHook", "fail", 1, unit="internal/hooks")],
        )
        self.rows = select(self.model, load_config())

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, rows):
        path = self.tmp / "selections.jsonl"
        path.write_text("".join(snap.dumps_json(r) for r in rows), encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(CHECK), str(self.model), str(path)], capture_output=True, text=True, check=False
        )

    def test_correct_selection_passes(self):
        proc = self.check(self.rows)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("failing_changes: 0", proc.stdout)

    def test_selection_without_reason_fails(self):
        rows = json.loads(json.dumps(self.rows))
        target = next(r for r in rows if r["tested_sha"] == sha("c"))
        target["selected"][0]["reasons"] = []
        proc = self.check(rows)
        self.assertEqual(proc.returncode, 1)
        self.assertIn(sha("c"), proc.stdout)
        self.assertIn("no reason", proc.stdout)
        self.assertIn("failing_changes: 1", proc.stdout)

    def test_missing_own_unit_and_partial_run_all_fail(self):
        rows = json.loads(json.dumps(self.rows))
        rt = next(r for r in rows if r["tested_sha"] == sha("2"))
        rt["selected"] = [s for s in rt["selected"] if s["unit"] != "test/realtime/new_test.exs"]
        run_all = next(r for r in rows if r["tested_sha"] == sha("e"))
        run_all["selected"] = run_all["selected"][1:]
        proc = self.check(rows)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("own units not selected", proc.stdout)
        self.assertIn("run_all without the whole universe", proc.stdout)
        self.assertIn("failing_changes: 2", proc.stdout)

    def test_missing_unit_of_the_base_fails(self):
        rows = json.loads(json.dumps(self.rows))
        p = next(r for r in rows if r["tested_sha"] == sha("p"))
        self.assertIn("internal/api", [s["unit"] for s in p["selected"]])
        p["selected"] = [s for s in p["selected"] if s["unit"] != "internal/api"]
        q = next(r for r in rows if r["tested_sha"] == sha("q"))
        self.assertEqual(q["selected"], [{"reasons": [f"base_failure:{sha('a')}"], "unit": "internal/hooks"}])
        q["selected"] = []
        proc = self.check(rows)
        self.assertEqual(proc.returncode, 1)
        self.assertIn(f"{sha('p')}: own units not selected: ['internal/api']", proc.stdout)
        self.assertIn(f"{sha('q')}: failing units of the base not selected: ['internal/hooks']", proc.stdout)
        self.assertIn("failing_changes: 2", proc.stdout)

    def test_unit_from_the_future_fails(self):
        rows = json.loads(json.dumps(self.rows))
        first = next(r for r in rows if r["tested_sha"] == sha("a"))
        first["universe"] = sorted(first["universe"] + ["internal/hooks"])
        proc = self.check(rows)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("universe units without a source", proc.stdout)

    def test_verifier_does_not_import_criba(self):
        source = CHECK.read_text(encoding="utf-8")
        self.assertNotIn("import criba", source)
        self.assertNotIn("from criba", source)


if __name__ == "__main__":
    unittest.main()
