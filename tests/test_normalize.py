"""Normalized model written by `normalize` (CONTRACT §7, §8.2)."""

import io
import json
import lzma
import tempfile
import unittest
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.freeze import freeze, reduce_log
from criba.normalize import FILES, normalize
from criba.parse_exunit import parse_exunit_log
from criba.parse_go import parse_go_log

ROOT = Path(__file__).resolve().parent.parent
GO = ROOT / "fixtures" / "go"
EXUNIT = ROOT / "fixtures" / "exunit"

AUTH, AUTH_SLUG = "supabase/auth", "supabase__auth"
RT, RT_SLUG = "supabase/realtime", "supabase__realtime"

# Commits printed by actions/checkout in the fixture logs.
A70 = "a70b486c9c3027530f60b850af796de7c67a69fb"  # 138410421703, 138410422301
A70_HEAD, A70_BASE = "f9ff75da459d1deaf99cf1bd565b7a23ab72b874", "10ef10789d1ee4fb422b448047e67e3e264c0482"
CD4 = "cd43def79c20e4106854fdc7a2511d57db13f20a"  # 133354826021
B8C = "b8c578f44f167927dd206ba3b223836e10e3d1c5"  # 125959204220
SHA_1775 = "1775fc5f52ab3ec72aed3bb1be68ab6e777e8f53"  # 135988439684
SHA_4D5 = "4d5e29e57fbf90e34aba2283d998529b506cf9d1"
SHA_9A2 = "9a2cfbaf5978aad17e6b84b329ab47a66aad25b8"  # 140462596528, push
SHA_5EC = "5ec2baf84fb39dfa17db68da3dea88193448e414"  # 141613741501, 141613741734, push

GO_REF, RT_REF = "1" * 40, "2" * 40


def _log(folder: Path, job_id: str) -> bytes:
    return lzma.decompress((folder / f"{job_id}.log.xz").read_bytes())


def _job(job_id, name, started, completed, conclusion="success"):
    return {
        "completed_at": completed,
        "conclusion": conclusion,
        "id": job_id,
        "name": name,
        "started_at": started,
        "status": "completed",
    }


def _attempt(store, repo, slug, run_id, n, created, started, head_sha, event, jobs, logs):
    store.put_json(
        snap.run_key(slug, run_id, n),
        repo,
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/attempts/{n}",
        {
            "conclusion": "failure",
            "created_at": created,
            "event": event,
            "head_branch": "main" if event == "push" else "feature",
            "head_sha": head_sha,
            "id": run_id,
            "run_attempt": n,
            "run_started_at": started,
        },
    )
    store.put_json(
        snap.jobs_key(slug, run_id, n),
        repo,
        f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/attempts/{n}/jobs",
        {"jobs": jobs, "total_count": len(jobs)},
    )
    for job_id, text in logs.items():
        store.put_log(snap.log_key(slug, job_id), repo, f"https://api.github.com/l/{job_id}", text)


def _changes(store, repo, slug, tested_sha, head_sha, base_sha, files):
    store.put_json(
        snap.changes_key(slug, tested_sha),
        repo,
        f"https://api.github.com/c/{tested_sha}",
        {
            "base_sha": base_sha,
            "files": [{"filename": f, "previous_filename": None, "status": "modified"} for f in files],
            "files_truncated": False,
            "head_sha": head_sha,
            "tested_sha": tested_sha,
        },
    )


def build_snapshot(root: Path) -> None:
    """A small snapshot of both repositories made of the fixture logs.

    auth run 100 is re-run: in attempt 2 the OrioleDB job is carried over;
    in attempt 1 the Multigres job is cancelled. realtime run 320 is re-run:
    attempt 2 runs partition 4 again (a second job of the same commit,
    variant and partition, with a passing log) and carries partition 3 over.
    The change of auth run 80 has no `changes/` object.
    """
    go = {j: _log(GO, j) for j in ("125959204220", "133354826021", "138410421703", "138410422301")}
    ex = {j: _log(EXUNIT, j) for j in ("135988439684", "140462596528", "141613741501", "141613741734")}
    store = snap.Snapshot(root)
    store.set_repo(AUTH, "2026-11-02T00:00:00Z", "2026-11-30T00:00:00Z", GO_REF)
    store.set_repo(RT, "2026-11-19T00:00:00Z", "2026-12-01T00:00:00Z", RT_REF)
    store.put_json(
        snap.tree_key(AUTH_SLUG, GO_REF),
        AUTH,
        "https://api.github.com/t/auth",
        {"committed_at": "2026-11-01T00:00:00Z", "ex_defs": {}, "ex_refs": {}, "files": ["go.mod"], "go_imports": {}, "ref_sha": GO_REF},
    )
    store.put_json(
        snap.tree_key(RT_SLUG, RT_REF),
        RT,
        "https://api.github.com/t/realtime",
        {
            "committed_at": "2026-11-18T00:00:00Z",
            "ex_defs": {},
            "ex_refs": {},
            "files": ["mix.exs", "test/realtime/gen_rpc_pub_sub_test.exs"],
            "go_imports": {},
            "ref_sha": RT_REF,
        },
    )

    # supabase/auth
    _attempt(
        store, AUTH, AUTH_SLUG, 80, 1, "2026-11-03T13:50:00Z", "2026-11-03T13:50:00Z", "5e6e6d6d219a204b633d7fd46b12ed686511ef1f",
        "pull_request",
        [_job(801, "Test / Multigres", "2026-11-03T13:51:00Z", "2026-11-03T14:10:00Z", "failure")],
        {801: go["125959204220"]},
    )
    _attempt(
        store, AUTH, AUTH_SLUG, 90, 1, "2026-11-16T14:10:00Z", "2026-11-16T14:10:00Z", "c1652fc1a785726c70cd20d3a0420a495b3aa480",
        "pull_request",
        [_job(901, "Test / OrioleDB", "2026-11-16T14:11:00Z", "2026-11-16T14:30:00Z", "failure")],
        {901: go["133354826021"]},
    )
    _attempt(
        store, AUTH, AUTH_SLUG, 100, 1, "2026-11-24T11:20:00Z", "2026-11-24T11:20:00Z", A70_HEAD, "pull_request",
        [
            _job(1001, "Test / OrioleDB", "2026-11-24T11:21:00Z", "2026-11-24T11:40:00.5Z"),
            _job(1002, "Test / Postgres", "2026-11-24T11:21:00Z", "2026-11-24T11:25:00Z", "failure"),
            _job(1003, "Test / Multigres", "2026-11-24T11:21:00Z", "2026-11-24T11:41:00Z", "cancelled"),
            _job(1004, "CRAP Report", "2026-11-24T11:21:00Z", "2026-11-24T11:22:00Z"),
        ],
        {1001: go["138410421703"], 1002: go["138410422301"], 1003: go["138410421703"]},
    )
    _attempt(
        store, AUTH, AUTH_SLUG, 100, 2, "2026-11-24T11:20:00Z", "2026-11-24T12:00:00Z", A70_HEAD, "pull_request",
        [
            _job(2001, "Test / OrioleDB", "2026-11-24T11:21:00Z", "2026-11-24T11:40:00Z"),
            _job(2002, "Test / Postgres", "2026-11-24T12:01:00Z", "2026-11-24T12:05:00Z", "failure"),
            _job(2003, "Test / Multigres", "2026-11-24T12:01:00Z", "2026-11-24T12:20:00Z"),
        ],
        {2002: go["138410422301"], 2003: go["138410421703"]},
    )
    _changes(store, AUTH, AUTH_SLUG, CD4, "c1652fc1a785726c70cd20d3a0420a495b3aa480", "52e120cc3afd8586fbf4d1a79cb728c7823fc4a2", ["internal/reloader/reloader.go"])
    _changes(store, AUTH, AUTH_SLUG, A70, A70_HEAD, A70_BASE, ["internal/conf/configuration.go", "README.md"])

    # supabase/realtime
    _attempt(
        store, RT, RT_SLUG, 300, 1, "2026-11-20T00:26:00Z", "2026-11-20T00:26:00Z", SHA_4D5, "pull_request",
        [_job(3001, "Tests (pg15 - Partition 1)", "2026-11-20T00:26:30Z", "2026-11-20T00:32:00Z", "failure")],
        {3001: ex["135988439684"]},
    )
    _attempt(
        store, RT, RT_SLUG, 310, 1, "2026-11-27T10:55:00Z", "2026-11-27T10:55:00Z", SHA_9A2, "push",
        [_job(3101, "Tests (pg17 - Partition 4)", "2026-11-27T10:55:30Z", "2026-11-27T11:00:00Z", "failure")],
        {3101: ex["140462596528"]},
    )
    _attempt(
        store, RT, RT_SLUG, 320, 1, "2026-11-30T03:30:00Z", "2026-11-30T03:30:00Z", SHA_5EC, "push",
        [
            _job(3201, "Tests (orioledb17 - Partition 4)", "2026-11-30T03:31:00Z", "2026-11-30T03:36:00Z"),
            _job(3202, "Tests (orioledb17 - Partition 3)", "2026-11-30T03:31:00Z", "2026-11-30T03:36:00Z"),
            _job(3205, "Asset Tests", "2026-11-30T03:31:00Z", "2026-11-30T03:32:00Z"),
        ],
        {3201: ex["141613741501"], 3202: ex["141613741734"]},
    )
    _attempt(
        store, RT, RT_SLUG, 320, 2, "2026-11-30T03:30:00Z", "2026-11-30T04:00:00Z", SHA_5EC, "push",
        [
            _job(3203, "Tests (orioledb17 - Partition 4)", "2026-11-30T04:01:00Z", "2026-11-30T04:06:00Z"),
            _job(3204, "Tests (orioledb17 - Partition 3)", "2026-11-30T03:31:00Z", "2026-11-30T03:36:00Z"),
        ],
        {3203: ex["141613741734"]},
    )
    _changes(store, RT, RT_SLUG, SHA_1775, SHA_4D5, "861465177b6206cd9231251965ef38175681e032", ["lib/realtime/presence.ex"])
    _changes(store, RT, RT_SLUG, SHA_9A2, SHA_9A2, None, ["lib/realtime/tenants.ex"])
    _changes(store, RT, RT_SLUG, SHA_5EC, SHA_5EC, None, ["test/realtime/gen_rpc_pub_sub_test.exs"])
    store.save(finished_download=True)


def _read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class NormalizeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        cls.full = base / "full"
        cls.slim = base / "slim"
        build_snapshot(cls.full)
        freeze(cls.full, cls.slim)
        cls.out = base / "out"
        normalize(cls.full, cls.out)
        cls.runs = _read_jsonl(cls.out / "runs.jsonl")
        cls.jobs = {j["job_id"]: j for j in _read_jsonl(cls.out / "jobs.jsonl")}
        cls.results = _read_jsonl(cls.out / "results.jsonl")
        cls.changes = _read_jsonl(cls.out / "changes.jsonl")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_writes_every_file(self):
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), sorted(FILES))
        manifest = (self.full / snap.MANIFEST).read_bytes()
        info = json.loads((self.out / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(info, {"manifest_sha256": snap.sha256_bytes(manifest)})
        trees = json.loads((self.out / "tree.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(trees), [AUTH, RT])
        self.assertEqual(trees[AUTH]["ref_sha"], GO_REF)
        self.assertEqual(trees[RT]["ref_sha"], RT_REF)

    def test_runs(self):
        keys = [(r["repo"], r["run_id"], r["run_attempt"]) for r in self.runs]
        self.assertEqual(
            keys,
            [(AUTH, 80, 1), (AUTH, 90, 1), (AUTH, 100, 1), (AUTH, 100, 2), (RT, 300, 1), (RT, 310, 1), (RT, 320, 1), (RT, 320, 2)],
        )
        self.assertEqual(
            sorted(self.runs[0]),
            sorted(["repo", "run_id", "run_attempt", "event", "head_sha", "head_branch", "created_at", "run_started_at", "conclusion"]),
        )
        self.assertEqual(self.runs[3]["run_started_at"], "2026-11-24T12:00:00Z")

    def test_only_test_jobs(self):
        self.assertNotIn(1004, self.jobs)
        self.assertNotIn(3205, self.jobs)
        self.assertEqual(len(self.jobs), 14)

    def test_job_fields_and_order(self):
        lines = _read_jsonl(self.out / "jobs.jsonl")
        keys = [(j["repo"], j["run_id"], j["run_attempt"], j["job_id"]) for j in lines]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(
            sorted(lines[0]),
            sorted(
                [
                    "repo", "run_id", "run_attempt", "job_id", "name", "variant", "partition", "conclusion",
                    "started_at", "completed_at", "duration_ms", "tested_sha", "head_sha", "base_sha", "flags",
                    "summary", "retry_ms",
                ]
            ),
        )

    def test_flags(self):
        expected = {
            801: [],
            901: [],
            1001: [],
            1002: ["no_test_results"],
            1003: ["cancelled"],
            2001: ["carried_over"],
            2002: ["no_test_results"],
            2003: [],
            3001: [],
            3101: ["retry_inconclusive"],
            3201: [],
            3202: [],
            3203: [],
            3204: ["carried_over"],
        }
        self.assertEqual({k: j["flags"] for k, j in self.jobs.items()}, expected)

    def test_variant_partition_and_commits(self):
        job = self.jobs[1001]
        self.assertEqual((job["variant"], job["partition"]), ("orioledb", None))
        self.assertEqual((job["tested_sha"], job["head_sha"], job["base_sha"]), (A70, A70_HEAD, A70_BASE))
        self.assertEqual(job["duration_ms"], 19 * 60 * 1000 + 500)
        self.assertIsNone(job["summary"])
        self.assertIsNone(job["retry_ms"])
        job = self.jobs[3201]
        self.assertEqual((job["variant"], job["partition"]), ("orioledb17", 4))
        self.assertEqual((job["tested_sha"], job["head_sha"], job["base_sha"]), (SHA_5EC, SHA_5EC, None))
        self.assertEqual(sorted(job["summary"]), ["doctests", "excluded", "failures", "finished_ms", "tests"])
        self.assertEqual(job["summary"]["failures"], 1)
        self.assertGreater(job["retry_ms"], 0)
        self.assertEqual(self.jobs[3001]["tested_sha"], SHA_1775)
        self.assertEqual(self.jobs[3001]["head_sha"], SHA_4D5)
        # A carried over job has no log: its commit is the attempt's head.
        self.assertEqual(self.jobs[2001]["tested_sha"], A70_HEAD)
        self.assertEqual(self.jobs[2001]["base_sha"], None)

    def test_no_results_from_carried_over_jobs(self):
        job_ids = {r["job_id"] for r in self.results}
        self.assertNotIn(2001, job_ids)
        self.assertNotIn(3204, job_ids)
        self.assertIn(1001, job_ids)

    def test_result_fields_and_order(self):
        self.assertEqual(
            sorted(self.results[0]),
            sorted(
                [
                    "repo", "run_id", "run_attempt", "job_id", "variant", "partition", "tested_sha", "unit", "name",
                    "subtest", "result", "duration_ms", "retry_attempt", "inferred", "log_line",
                ]
            ),
        )
        keys = [(r["repo"], r["run_id"], r["run_attempt"], r["job_id"], r["log_line"], r["name"]) for r in self.results]
        self.assertEqual(keys, sorted(keys))
        for r in self.results:
            self.assertEqual(r["tested_sha"], self.jobs[r["job_id"]]["tested_sha"])
            self.assertEqual(r["variant"], self.jobs[r["job_id"]]["variant"])

    def test_go_results_match_golden(self):
        golden = _read_jsonl(GO / "133354826021.golden.jsonl")
        got = [r for r in self.results if r["job_id"] == 901]
        fields = ("name", "subtest", "variant", "result", "duration_ms", "unit")
        self.assertEqual([{f: r[f] for f in fields} for r in got], [{f: g[f] for f in fields} for g in golden])

    def test_go_packages(self):
        packages = _read_jsonl(self.out / "packages.jsonl")
        keys = [(p["repo"], p["run_id"], p["run_attempt"], p["job_id"], p["log_line"]) for p in packages]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual({p["repo"] for p in packages}, {AUTH})
        # A carried over job has no log, so it has no package lines.
        self.assertNotIn(2001, {p["job_id"] for p in packages})
        parsed = parse_go_log(reduce_log(_log(GO, "133354826021")), "orioledb", "github.com/supabase/auth").packages
        self.assertTrue(parsed)
        self.assertEqual(
            [p for p in packages if p["job_id"] == 901],
            [dict(p, job_id=901, repo=AUTH, run_attempt=1, run_id=90) for p in parsed],
        )

    def test_inferred_pass_between_jobs(self):
        failed = [g for g in _read_jsonl(EXUNIT / "141613741501.golden.jsonl") if g["result"] == "fail"]
        self.assertEqual(len(failed), 1)
        summary_line = parse_exunit_log(reduce_log(_log(EXUNIT, "141613741734")), "orioledb17", 4).summary_line
        between = [r for r in self.results if r["inferred"] and r["retry_attempt"] == 1]
        self.assertEqual(
            between,
            [
                {
                    "duration_ms": None,
                    "inferred": True,
                    "job_id": 3203,
                    "log_line": summary_line,
                    "name": failed[0]["name"],
                    "partition": 4,
                    "repo": RT,
                    "result": "pass",
                    "retry_attempt": 1,
                    "run_attempt": 2,
                    "run_id": 320,
                    "subtest": None,
                    "tested_sha": SHA_5EC,
                    "unit": failed[0]["unit"],
                    "variant": "orioledb17",
                }
            ],
        )
        # The job of partition 3 is not of the same partition.
        self.assertEqual([r for r in self.results if r["job_id"] == 3202], [])

    def test_retry_records(self):
        rows = [(r["result"], r["retry_attempt"], r["inferred"]) for r in self.results if r["job_id"] == 3201]
        self.assertEqual(rows, [("fail", 1, False), ("pass", 2, True)])
        rows = [(r["result"], r["retry_attempt"]) for r in self.results if r["job_id"] == 3101]
        self.assertEqual(rows, [("fail", 1)])

    def test_changes(self):
        keys = [(c["repo"], c["tested_sha"]) for c in self.changes]
        self.assertEqual(keys, [(AUTH, B8C), (AUTH, CD4), (RT, SHA_1775), (AUTH, A70), (RT, SHA_9A2), (RT, SHA_5EC)])
        by_sha = {c["tested_sha"]: c for c in self.changes}
        a70 = by_sha[A70]
        self.assertEqual(a70["t"], "2026-11-24T11:20:00Z")
        self.assertEqual(a70["run_ids"], [100])
        self.assertEqual((a70["head_sha"], a70["base_sha"], a70["event"]), (A70_HEAD, A70_BASE, "pull_request"))
        self.assertEqual([f["filename"] for f in a70["files"]], ["README.md", "internal/conf/configuration.go"])
        self.assertIs(a70["files_truncated"], False)
        # Without a changes/ object the files are unknown.
        self.assertEqual(by_sha[B8C]["files"], [])
        self.assertIs(by_sha[B8C]["files_truncated"], True)
        self.assertEqual(by_sha[SHA_5EC]["event"], "push")
        self.assertEqual(by_sha[SHA_5EC]["run_ids"], [320])
        # The carried over job's fallback commit is not a change.
        self.assertNotIn(A70_HEAD, by_sha)
        self.assertEqual(
            sorted(self.changes[0]),
            sorted(["repo", "tested_sha", "head_sha", "base_sha", "event", "t", "run_ids", "files", "files_truncated"]),
        )

    def test_deterministic(self):
        again = Path(self.tmp.name) / "again"
        normalize(self.full, again)
        for name in FILES:
            self.assertEqual((again / name).read_bytes(), (self.out / name).read_bytes(), name)

    def test_frozen_snapshot_gives_same_model(self):
        frozen = Path(self.tmp.name) / "frozen"
        normalize(self.slim, frozen)
        for name in FILES:
            if name == "snapshot.json":
                continue
            self.assertEqual((frozen / name).read_bytes(), (self.out / name).read_bytes(), name)

    def test_tampered_object_is_refused(self):
        tampered = Path(self.tmp.name) / "tampered"
        freeze(self.full, tampered)
        key = snap.log_key(AUTH_SLUG, 901)
        path = tampered / key
        path.write_bytes(path.read_bytes() + b"\0")
        with self.assertRaises(snap.SnapshotError):
            normalize(tampered, Path(self.tmp.name) / "tampered-out")

    def test_cli(self):
        out = Path(self.tmp.name) / "cli"
        stdout, stderr = io.StringIO(), io.StringIO()
        code = cli.main(["normalize", "--snapshot", str(self.full), "--out", str(out)], env={}, stdout=stdout, stderr=stderr)
        self.assertEqual(code, 0, stderr.getvalue())
        counts = json.loads(stdout.getvalue())
        self.assertEqual(counts["jobs"], 14)
        self.assertEqual(counts["changes"], 6)
        self.assertEqual((out / "normalized" / "results.jsonl").read_bytes(), (self.out / "results.jsonl").read_bytes())
        code = cli.main(["normalize", "--snapshot", str(out / "missing"), "--out", str(out)], env={}, stdout=io.StringIO(), stderr=stderr)
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
