"""Download against a fake GitHub transport, without network (CONTRACT §5.1, §5.2)."""

import io
import json
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.parse
from pathlib import Path

from criba import cli
from criba import snapshot as snap
from criba.config import load_config
from criba.download import list_runs, parse_time
from criba.github import Client, Response

REPO = "supabase/auth"
SINCE = "2026-11-02T00:00:00Z"
UNTIL = "2026-11-04T00:00:00Z"
LOG_HOST = "results-receiver.example"
TAR_HOST = "codeload.example"
TOKEN = "test-token"

REF_SHA = "a" * 40
REF_DATE = "2026-11-01T12:00:00Z"
PR_TESTED = "c" * 40  # test merge commit of a pull request
PR_HEAD = "d" * 40
PR_BASE = "e" * 40
PUSH_SHA = "f" * 40


def _head_sha(run_id):
    return format(run_id, "040x")


def _tarball():
    """A tiny Go module: `cmd` imports `internal/api`, which imports the root."""
    files = {
        "go.mod": "module github.com/supabase/auth\n",
        "main.go": 'package main\n\nimport "github.com/supabase/auth/cmd"\n\nfunc main() { cmd.Run() }\n',
        "cmd/root.go": 'package cmd\n\nimport (\n\t"fmt"\n\t"github.com/supabase/auth/internal/api"\n)\n',
        "internal/api/api.go": 'package api\n\nimport "github.com/supabase/auth"\n',
        "internal/api/api_test.go": "package api\n",
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"supabase-auth-aaaaaaa/{path}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _run(run_id, created, attempts=1, status="completed"):
    return {"id": run_id, "created_at": created, "run_attempt": attempts, "status": status}


def _job(job_id, name, started, conclusion="success"):
    return {"id": job_id, "name": name, "status": "completed", "conclusion": conclusion, "started_at": started}


class FakeGitHub:
    """Serves a small workflow history; pages hold `page_size` items."""

    def __init__(self):
        self.calls = []  # (url, headers)
        self.page_size = 1
        self.at_cap = set()  # `created` values answered with total_count 1000
        self.offline = False
        self.runs = [
            _run(101, "2026-11-02T05:00:00Z", attempts=2),
            _run(102, "2026-11-02T07:00:00Z"),
            _run(103, "2026-11-03T08:00:00Z"),
            _run(104, "2026-11-03T09:00:00Z", status="in_progress"),
        ]
        self.attempts = {
            (101, 1): "2026-11-02T05:00:10Z",
            (101, 2): "2026-11-02T06:00:00Z",
            (102, 1): "2026-11-02T07:00:10Z",
            (103, 1): "2026-11-03T08:00:10Z",
        }
        self.jobs = {
            (101, 1): [
                _job(1001, "Test / Postgres", "2026-11-02T05:01:00Z"),
                _job(1002, "Test / OrioleDB", "2026-11-02T05:01:00Z", "failure"),
                _job(1003, "Asset Tests", "2026-11-02T05:01:00Z"),
            ],
            (101, 2): [
                # Carried over from attempt 1: started before the attempt.
                _job(2001, "Test / Postgres", "2026-11-02T05:01:00Z"),
                _job(2002, "Test / OrioleDB", "2026-11-02T06:01:00Z"),
                _job(2003, "Asset Tests", "2026-11-02T05:01:00Z"),
            ],
            (102, 1): [_job(3001, "Test / Multigres", "2026-11-02T07:01:00Z")],
            (103, 1): [_job(4001, "Test / Postgres", "2026-11-03T08:01:00Z")],
        }

    def logs(self, job_id):
        lines = [f"log of job {job_id}"]
        if job_id in (1001, 1002, 2002):
            lines += [
                f"HEAD is now at {PR_TESTED[:7]} Merge {PR_HEAD} into {PR_BASE}",
                "[command]/usr/bin/git log -1 --format=%H",
                PR_TESTED,
            ]
        elif job_id == 3001:
            lines += ["[command]/usr/bin/git log -1 --format=%H", PUSH_SHA]
        # Job 4001 prints no checkout lines: its change is the attempt's head.
        return "".join(f"2026-11-02T05:01:00.0000000Z {line}\n" for line in lines).encode()

    def commit_files(self, sha):
        if sha == _head_sha(103):
            return [{"filename": f"f{i:03d}.go", "status": "modified"} for i in range(299, -1, -1)]
        return [
            {"filename": "z.go", "status": "added"},
            {"filename": "a/b.go", "status": "renamed", "previous_filename": "a/old.go"},
        ]

    def api_calls(self, fragment):
        return [url for url, _ in self.calls if fragment in url]

    def __call__(self, method, url, headers):
        self.calls.append((url, dict(headers)))
        if self.offline:
            raise urllib.error.URLError("no route to host")
        parts = urllib.parse.urlsplit(url)
        query = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
        path = parts.path.split("/")
        if parts.netloc == LOG_HOST:
            return Response(200, {}, self.logs(int(path[-1])))
        if parts.netloc == TAR_HOST:
            return Response(200, {}, _tarball())
        if parts.path == "/rate_limit":
            return Response(200, {"x-ratelimit-remaining": "4999"}, b'{"resources":{}}')
        if parts.path == f"/repos/{REPO}":
            return Response(200, {}, json.dumps({"default_branch": "master"}).encode())
        if parts.path == f"/repos/{REPO}/commits":
            body = [{"sha": REF_SHA, "commit": {"committer": {"date": REF_DATE}}}]
            return Response(200, {}, json.dumps(body).encode())
        if path[-2] == "commits":
            return Response(200, {}, json.dumps({"files": self.commit_files(path[-1])}).encode())
        if path[-2] == "compare":
            return Response(200, {}, json.dumps({"files": self.commit_files(None)}).encode())
        if path[-2] == "tarball":
            return Response(302, {"location": f"https://{TAR_HOST}/tar/{path[-1]}"}, b"")
        if path[-1] == "runs" and "workflows" in path:
            start, end = (parse_time(t) for t in query["created"].split(".."))
            items = [r for r in self.runs if start <= parse_time(r["created_at"]) <= end]
            total = 1000 if query["created"] in self.at_cap else len(items)
            return self._page(parts, query, "workflow_runs", items, total)
        if path[-1] == "jobs" and "attempts" in path:
            items = self.jobs[(int(path[-4]), int(path[-2]))]
            return self._page(parts, query, "jobs", items, len(items))
        if "attempts" in path:
            run_id, n = int(path[-3]), int(path[-1])
            body = {
                "head_sha": _head_sha(run_id),
                "id": run_id,
                "run_attempt": n,
                "run_started_at": self.attempts[(run_id, n)],
            }
            return Response(200, {}, json.dumps(body).encode())
        if path[-1] == "logs":
            return Response(302, {"location": f"https://{LOG_HOST}/logs/{path[-2]}?sig=x"}, b"")
        return Response(404, {}, b'{"message":"Not Found"}')

    def _page(self, parts, query, key, items, total):
        page = int(query.get("page", "1"))
        start = (page - 1) * self.page_size
        body = {key: items[start : start + self.page_size], "total_count": total}
        headers = {}
        if start + self.page_size < len(items):
            next_query = urllib.parse.urlencode({**query, "page": page + 1}, safe=":")
            headers["link"] = f'<{parts.scheme}://{parts.netloc}{parts.path}?{next_query}>; rel="next"'
        return Response(200, headers, json.dumps(body).encode())


def _download(fake, out, env=None, repo=REPO):
    stdout, stderr = io.StringIO(), io.StringIO()
    argv = ["download", "--since", SINCE, "--until", UNTIL, "--out", str(out), "--repo", repo]
    env = {"GITHUB_TOKEN": TOKEN} if env is None else env
    code = cli.main(argv, env=env, transport=fake, stdout=stdout, stderr=stderr)
    return code, stdout.getvalue(), stderr.getvalue()


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "snap"
        self.fake = FakeGitHub()
        self.repo = load_config()[REPO]

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self):
        return json.loads((self.out / snap.MANIFEST).read_text(encoding="utf-8"))

    def test_pagination_follows_link_next(self):
        client = Client(TOKEN, transport=self.fake, sleep=lambda s: None)
        url = "https://api.github.com/repos/supabase/auth/actions/workflows/test.yml/runs?created=2026-11-02T00:00:00Z..2026-11-03T23:59:59Z&per_page=100"
        items, total = client.paginate(url, "workflow_runs")
        self.assertEqual([r["id"] for r in items], [101, 102, 103, 104])
        self.assertEqual(total, 4)
        pages = [u for u, _ in self.fake.calls]
        self.assertEqual(len(pages), 4)
        self.assertIn("page=4", pages[-1])

    def test_day_at_cap_is_split_in_hours(self):
        day = "2026-11-02T00:00:00Z..2026-11-02T23:59:59Z"
        self.fake.at_cap.add(day)
        client = Client(TOKEN, transport=self.fake, sleep=lambda s: None)
        runs = list_runs(client, self.repo, parse_time(SINCE), parse_time(UNTIL))
        self.assertEqual([r["id"] for r in runs], [101, 102, 103, 104])
        created = [urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)["created"][0] for u, _ in self.fake.calls]
        # The capped day is asked once (first page only), then hour by hour.
        self.assertEqual(created.count(day), 1)
        hours = sorted({c for c in created if c.startswith("2026-11-02") and c != day})
        self.assertEqual(len(hours), 24)
        self.assertIn("2026-11-02T05:00:00Z..2026-11-02T05:59:59Z", hours)
        self.assertNotIn("2026-11-03T00:00:00Z..2026-11-03T00:59:59Z", created)

    def test_only_executed_test_jobs_have_logs(self):
        code, stdout, stderr = _download(self.fake, self.out)
        self.assertEqual(code, 0, stderr)
        keys = {o["key"] for o in self.manifest()["objects"]}
        logs = sorted(k for k in keys if k.endswith(".log.xz"))
        self.assertEqual(
            logs,
            [snap.log_key(self.repo.slug, j) for j in (1001, 1002, 2002, 3001, 4001)],
        )
        # Carried-over and non-test jobs are kept in the job lists only.
        jobs = json.loads((self.out / snap.jobs_key(self.repo.slug, 101, 2)).read_text(encoding="utf-8"))
        self.assertEqual([j["id"] for j in jobs["jobs"]], [2001, 2002, 2003])
        for job_id in (1003, 2001, 2003):
            self.assertEqual(self.fake.api_calls(f"/jobs/{job_id}/logs"), [])
        # Runs that are not completed are not fetched.
        self.assertEqual(self.fake.api_calls("/runs/104/"), [])
        self.assertIn(snap.run_key(self.repo.slug, 101, 2), keys)

    def test_second_download_stores_nothing_new(self):
        code, stdout, _ = _download(self.fake, self.out)
        self.assertEqual(code, 0)
        first = json.loads(stdout)
        self.assertEqual(first["present"], 0)
        self.assertEqual(first["new"], len(self.manifest()["objects"]))
        before = (self.out / snap.MANIFEST).read_bytes()

        second_fake = FakeGitHub()
        code, stdout, _ = _download(second_fake, self.out)
        self.assertEqual(code, 0)
        second = json.loads(stdout)
        self.assertEqual(second, {"new": 0, "present": first["new"]})
        self.assertEqual(self.manifest()["last_download"], second)
        self.assertEqual(second_fake.api_calls("/attempts/"), [])
        self.assertEqual(second_fake.api_calls("/logs"), [])
        self.assertEqual(second_fake.api_calls("/compare/"), [])
        self.assertEqual(second_fake.api_calls("/commits/"), [])
        self.assertEqual(second_fake.api_calls("/tarball/"), [])
        # Listings are asked again; objects are unchanged.
        self.assertNotEqual(second_fake.api_calls("/workflows/test.yml/runs"), [])
        objects = lambda m: json.loads(m)["objects"]
        self.assertEqual(objects(before), self.manifest()["objects"])

    def test_log_redirect_is_followed_without_authorization(self):
        code, _, stderr = _download(self.fake, self.out)
        self.assertEqual(code, 0, stderr)
        api_headers = dict(self.fake.calls[0][1])
        self.assertEqual(api_headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(api_headers["Accept"], "application/vnd.github+json")
        self.assertEqual(api_headers["X-GitHub-Api-Version"], "2026-03-10")
        blob_calls = [(u, h) for u, h in self.fake.calls if urllib.parse.urlsplit(u).netloc == LOG_HOST]
        self.assertEqual(len(blob_calls), 5)
        for _, headers in blob_calls:
            self.assertNotIn("Authorization", headers)
            self.assertNotIn("authorization", {k.lower() for k in headers})
        stored = snap.Snapshot(self.out).read_log(snap.log_key(self.repo.slug, 2002))
        self.assertEqual(stored, self.fake.logs(2002))

    def test_changes_per_tested_commit(self):
        code, _, stderr = _download(self.fake, self.out)
        self.assertEqual(code, 0, stderr)
        slug = self.repo.slug
        keys = {o["key"] for o in self.manifest()["objects"] if o["kind"] == "changes"}
        self.assertEqual(keys, {snap.changes_key(slug, s) for s in (PR_TESTED, PUSH_SHA, _head_sha(103))})
        # Three jobs share the pull request's tested commit: one compare call.
        self.assertEqual(
            self.fake.api_calls("/compare/"),
            [f"https://api.github.com/repos/{REPO}/compare/{PR_BASE}...{PR_HEAD}"],
        )
        store = snap.Snapshot(self.out)
        pr = store.read_json(snap.changes_key(slug, PR_TESTED))
        self.assertEqual(
            pr,
            {
                "base_sha": PR_BASE,
                "files": [
                    {"filename": "a/b.go", "previous_filename": "a/old.go", "status": "renamed"},
                    {"filename": "z.go", "previous_filename": None, "status": "added"},
                ],
                "files_truncated": False,
                "head_sha": PR_HEAD,
                "tested_sha": PR_TESTED,
            },
        )
        push = store.read_json(snap.changes_key(slug, PUSH_SHA))
        self.assertEqual((push["base_sha"], push["head_sha"]), (None, _head_sha(102)))
        self.assertEqual(self.fake.api_calls(f"/commits/{PUSH_SHA}"), [f"https://api.github.com/repos/{REPO}/commits/{PUSH_SHA}"])
        # Without checkout lines the change is the attempt's head; 300 files truncate.
        fallback = store.read_json(snap.changes_key(slug, _head_sha(103)))
        self.assertEqual(fallback["tested_sha"], _head_sha(103))
        self.assertTrue(fallback["files_truncated"])
        names = [f["filename"] for f in fallback["files"]]
        self.assertEqual(names, sorted(names))
        entry = store.objects[snap.changes_key(slug, PR_TESTED)]
        self.assertEqual(entry["source"], f"https://api.github.com/repos/{REPO}/compare/{PR_BASE}...{PR_HEAD}")

    def test_reference_tree_index(self):
        code, _, stderr = _download(self.fake, self.out)
        self.assertEqual(code, 0, stderr)
        manifest = self.manifest()
        self.assertEqual(manifest["repos"], [{"name": REPO, "ref_sha": REF_SHA, "since": SINCE, "until": UNTIL}])
        listing = self.fake.api_calls(f"/repos/{REPO}/commits?")
        self.assertEqual(len(listing), 1)
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(listing[0]).query)
        self.assertEqual(query, {"sha": ["master"], "until": [SINCE], "per_page": ["1"]})
        tar_calls = [h for u, h in self.fake.calls if urllib.parse.urlsplit(u).netloc == TAR_HOST]
        self.assertEqual(len(tar_calls), 1)
        self.assertNotIn("Authorization", tar_calls[0])
        index = snap.Snapshot(self.out).read_json(snap.tree_key(self.repo.slug, REF_SHA))
        self.assertEqual(index["ref_sha"], REF_SHA)
        self.assertEqual(index["committed_at"], REF_DATE)
        self.assertEqual(
            index["files"],
            ["cmd/root.go", "go.mod", "internal/api/api.go", "internal/api/api_test.go", "main.go"],
        )
        self.assertEqual(index["go_imports"], {".": ["cmd"], "cmd": ["internal/api"], "internal/api": ["."]})
        # The tarball itself is not stored.
        kinds = sorted({o["kind"] for o in manifest["objects"]})
        self.assertEqual(kinds, ["changes", "jobs", "log", "run", "tree"])

    def test_exit_77_without_token(self):
        for env in ({}, {"GITHUB_TOKEN": ""}):
            code, _, stderr = _download(self.fake, self.out, env=env)
            self.assertEqual(code, 77)
            self.assertIn("GITHUB_TOKEN", stderr)
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(self.out.exists())

    def test_exit_77_without_network(self):
        self.fake.offline = True
        code, _, _ = _download(self.fake, self.out)
        self.assertEqual(code, 77)
        self.assertEqual(len(self.fake.calls), 1)
        self.assertTrue(self.fake.calls[0][0].endswith("/rate_limit"))
        self.assertFalse(self.out.exists())

    def test_wrong_usage_exits_2(self):
        # Every subcommand is implemented; exit 2 is for wrong usage (§3).
        for argv, message in (
            (["download", "--since", UNTIL, "--until", SINCE, "--out", str(self.out)], "--since must be earlier"),
            (["download", "--since", "yesterday", "--until", UNTIL, "--out", str(self.out)], "invalid time"),
            (["download", "--since", SINCE, "--until", UNTIL, "--out", str(self.out), "--repo", "a/b"], "not in criba.toml"),
        ):
            stderr = io.StringIO()
            code = cli.main(argv, env={"GITHUB_TOKEN": TOKEN}, transport=self.fake, stdout=io.StringIO(), stderr=stderr)
            self.assertEqual(code, 2, argv)
            self.assertIn(message, stderr.getvalue())
        self.assertEqual(self.fake.calls, [])
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
