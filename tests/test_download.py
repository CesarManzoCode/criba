"""Download against a fake GitHub transport, without network (CONTRACT §5.1, §5.2)."""

import io
import json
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
TOKEN = "test-token"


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
        return f"2026-11-02T05:01:00.0000000Z log of job {job_id}\n".encode()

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
        if parts.path == "/rate_limit":
            return Response(200, {"x-ratelimit-remaining": "4999"}, b'{"resources":{}}')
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
            body = {"id": run_id, "run_attempt": n, "run_started_at": self.attempts[(run_id, n)]}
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

    def test_unimplemented_command_exits_2(self):
        stderr = io.StringIO()
        code = cli.main(["run", "--snapshot", "a", "--out", "b"], env={}, stdout=io.StringIO(), stderr=stderr)
        self.assertEqual(code, 2)
        self.assertIn("not implemented", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
