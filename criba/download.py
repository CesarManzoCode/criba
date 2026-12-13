"""Download of runs, attempts, job lists, test-job logs, changed files and
the reference tree (CONTRACT §5.1).

Each change of the window is the tested commit of a test job (§6), read from
its log by `criba.checkout`; its changed files are stored once as
`changes/<tested_sha>.json`. The reference tree is indexed on the fly from
the tarball (§5.3); the tarball itself is not kept.
"""

import sys
import tarfile
from datetime import datetime, timedelta, timezone

from criba import snapshot as snap
from criba.checkout import tested_change
from criba.config import RepoConfig
from criba.github import Client, GitHubError, api_url
from criba.tree import build_index

# The API answers at most this many results to a filtered search (§5.1).
SEARCH_CAP = 1000
PER_PAGE = 100
# The compare and commit endpoints list at most this many files (§5.1).
FILES_CAP = 300

DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
SECOND = timedelta(seconds=1)


def parse_time(value: str) -> datetime:
    """ISO 8601 date or date-time; naive values are taken as UTC."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_time(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def split_window(since: datetime, until: datetime, step: timedelta) -> list[tuple[datetime, datetime]]:
    """Split `[since, until)` into half-open slices aligned to UTC days
    (`step == DAY`) or hours (`step == HOUR`)."""
    slices = []
    start = since
    while start < until:
        if step == DAY:
            boundary = start.replace(hour=0, minute=0, second=0, microsecond=0) + DAY
        else:
            boundary = start.replace(minute=0, second=0, microsecond=0) + HOUR
        end = min(boundary, until)
        slices.append((start, end))
        start = end
    return slices


def _runs_url(repo: RepoConfig, start: datetime, end: datetime) -> str:
    # `created=A..B` is inclusive at both ends; the slice is half-open.
    created = f"{format_time(start)}..{format_time(end - SECOND)}"
    return api_url(
        f"/repos/{repo.name}/actions/workflows/{repo.workflow}/runs",
        {"created": created, "per_page": PER_PAGE},
    )


def list_runs(client: Client, repo: RepoConfig, since: datetime, until: datetime) -> list[dict]:
    """Every run of the workflow created in `[since, until)`, ordered by id.

    The window is queried per UTC day; a day whose search reaches the API
    cap is queried again per hour. An hour at the cap is an error.
    """
    runs: dict[int, dict] = {}
    for day_start, day_end in split_window(since, until, DAY):
        items, total = client.paginate(_runs_url(repo, day_start, day_end), "workflow_runs", cap=SEARCH_CAP)
        if (total or 0) >= SEARCH_CAP or len(items) >= SEARCH_CAP:
            items = []
            for hour_start, hour_end in split_window(day_start, day_end, HOUR):
                url = _runs_url(repo, hour_start, hour_end)
                hour_items, hour_total = client.paginate(url, "workflow_runs", cap=SEARCH_CAP)
                if (hour_total or 0) >= SEARCH_CAP or len(hour_items) >= SEARCH_CAP:
                    raise GitHubError(f"{url}: {SEARCH_CAP} or more runs in one hour")
                items.extend(hour_items)
        for run in items:
            created = parse_time(run["created_at"])
            if since <= created < until:
                runs[run["id"]] = run
    return [runs[k] for k in sorted(runs)]


def is_carried_over(job: dict, attempt: dict) -> bool:
    """A job copied from an earlier attempt started before this attempt did."""
    started = job.get("started_at")
    run_started = attempt.get("run_started_at")
    if not started or not run_started:
        return False
    return parse_time(started) < parse_time(run_started)


def is_executed(job: dict) -> bool:
    return job.get("status") == "completed" and job.get("conclusion") != "skipped" and bool(job.get("started_at"))


def reference_commit(client: Client, repo: RepoConfig, since: datetime) -> tuple[str, str]:
    """`(sha, committed_at)` of the last default-branch commit before `since`."""
    info = client.get_json(api_url(f"/repos/{repo.name}"))
    branch = info.get("default_branch")
    if not branch:
        raise GitHubError(f"{repo.name}: no default_branch")
    url = api_url(f"/repos/{repo.name}/commits", {"sha": branch, "until": format_time(since), "per_page": 1})
    commits = client.get_json(url)
    if not isinstance(commits, list) or not commits:
        raise GitHubError(f"{url}: no commit before {format_time(since)}")
    commit = commits[0]
    return commit["sha"], commit["commit"]["committer"]["date"]


def changes_url(repo: RepoConfig, change: dict) -> str:
    """`compare base...head` for a pull request, `commits/{sha}` otherwise."""
    if change["base_sha"]:
        return api_url(f"/repos/{repo.name}/compare/{change['base_sha']}...{change['head_sha']}")
    return api_url(f"/repos/{repo.name}/commits/{change['tested_sha']}")


def changes_object(change: dict, data: dict) -> dict:
    """Stored form of a change: the commits of §6 plus its files, sorted by
    path, and `files_truncated` when the API list reached its cap."""
    files = [
        {
            "filename": f["filename"],
            "previous_filename": f.get("previous_filename"),
            "status": f.get("status"),
        }
        for f in data.get("files") or []
    ]
    files.sort(key=lambda f: f["filename"])
    return {
        "base_sha": change["base_sha"],
        "files": files,
        "files_truncated": len(files) >= FILES_CAP,
        "head_sha": change["head_sha"],
        "tested_sha": change["tested_sha"],
    }


class _Fetcher:
    """Stores objects that are not in the snapshot yet and reads back the
    ones that are, counting `new` and `present` through the snapshot."""

    def __init__(self, client: Client, snapshot: snap.Snapshot, repo: RepoConfig, err):
        self.client = client
        self.snapshot = snapshot
        self.repo = repo
        self.err = err
        self._changes_seen: set[str] = set()

    def json_object(self, key: str, url: str, fetch) -> dict:
        if self.snapshot.has(key):
            self.snapshot.mark_present(key)
            return self.snapshot.read_json(key)
        obj = fetch(url)
        self.snapshot.put_json(key, self.repo.name, url, obj)
        return obj

    def log(self, job: dict) -> bytes | None:
        """The job's log text, stored if new; None if GitHub lost it."""
        key = snap.log_key(self.repo.slug, job["id"])
        if self.snapshot.has(key):
            self.snapshot.mark_present(key)
            return self.snapshot.read_log(key)
        url = api_url(f"/repos/{self.repo.name}/actions/jobs/{job['id']}/logs")
        text = self.client.get_log(url)
        if text is None:
            print(f"criba: {self.repo.name}: log of job {job['id']} is gone", file=self.err)
            return None
        self.snapshot.put_log(key, self.repo.name, url, text)
        return text

    def changes(self, change: dict) -> None:
        """Changed files of a change, once per `tested_sha` and session."""
        key = snap.changes_key(self.repo.slug, change["tested_sha"])
        if key in self._changes_seen:
            return
        self._changes_seen.add(key)
        if self.snapshot.has(key):
            self.snapshot.mark_present(key)
            return
        url = changes_url(self.repo, change)
        data = self.client.get_json_or_none(url)
        if data is None:
            print(f"criba: {self.repo.name}: changed files of {change['tested_sha']} are gone", file=self.err)
            return
        self.snapshot.put_json(key, self.repo.name, url, changes_object(change, data))

    def tree(self, ref_sha: str, committed_at: str) -> None:
        key = snap.tree_key(self.repo.slug, ref_sha)
        if self.snapshot.has(key):
            self.snapshot.mark_present(key)
            return
        url = api_url(f"/repos/{self.repo.name}/tarball/{ref_sha}")
        tarball = self.client.get_redirected(url)
        if tarball is None:
            raise GitHubError(f"GET {url}: tarball not found")
        try:
            index = build_index(tarball, ref_sha, committed_at, self.repo.go_module)
        except (tarfile.TarError, EOFError) as e:
            raise GitHubError(f"GET {url}: unreadable tarball: {e}") from e
        self.snapshot.put_json(key, self.repo.name, url, index)


def _get_jobs(client: Client, url: str) -> dict:
    jobs, total = client.paginate(url, "jobs")
    return {"jobs": jobs, "total_count": total if total is not None else len(jobs)}


def download_repo(
    client: Client,
    snapshot: snap.Snapshot,
    repo: RepoConfig,
    since: datetime,
    until: datetime,
    err=sys.stderr,
) -> None:
    """Download one repository's runs in `[since, until)` into `snapshot`.

    The manifest is saved after each run so an interrupted download keeps
    what it stored.
    """
    fetch = _Fetcher(client, snapshot, repo, err)
    ref_sha, committed_at = reference_commit(client, repo, since)
    fetch.tree(ref_sha, committed_at)
    snapshot.set_repo(repo.name, format_time(since), format_time(until), ref_sha)
    snapshot.save()

    base = f"/repos/{repo.name}/actions/runs"
    for run in list_runs(client, repo, since, until):
        if run.get("status") != "completed":
            continue
        run_id = run["id"]
        for n in range(1, int(run.get("run_attempt") or 1) + 1):
            attempt = fetch.json_object(
                snap.run_key(repo.slug, run_id, n),
                api_url(f"{base}/{run_id}/attempts/{n}"),
                client.get_json,
            )
            jobs = fetch.json_object(
                snap.jobs_key(repo.slug, run_id, n),
                api_url(f"{base}/{run_id}/attempts/{n}/jobs", {"per_page": PER_PAGE}),
                lambda url: _get_jobs(client, url),
            )
            head_sha = attempt.get("head_sha") or run.get("head_sha")
            for job in sorted(jobs["jobs"], key=lambda j: j["id"]):
                if repo.match_job(job.get("name") or "") is None:
                    continue  # kept in the job list only
                if not is_executed(job) or is_carried_over(job, attempt):
                    continue
                change = tested_change(fetch.log(job), head_sha)
                if change["tested_sha"]:
                    fetch.changes(change)
        snapshot.save()


def download(
    client: Client,
    snapshot: snap.Snapshot,
    repos: list[RepoConfig],
    since: datetime,
    until: datetime,
    err=sys.stderr,
) -> dict:
    """Download every repository and write the manifest with
    `last_download`. Returns `last_download`."""
    try:
        for repo in repos:
            download_repo(client, snapshot, repo, since, until, err)
    except BaseException:
        snapshot.save()
        raise
    snapshot.save(finished_download=True)
    return snapshot.last_download
