#!/usr/bin/env python3
"""Deterministic synthetic history with seeded truth (CONTRACT §15, D12).

Writes `OUT/snapshot/` in the `criba-snapshot/1` format (through
`criba.snapshot`) and `OUT/seeded.json`, the truth seeded into it. `OUT`
defaults to this directory. No randomness and no clock: SHAs are SHA-1 of
fixed labels, ids are counters and every time is derived from a fixed base,
so two runs write the same bytes.

The history covers `supabase/auth` (Go, `Test / <Variant>` jobs) and
`supabase/realtime` (ExUnit, `Tests (<variant> - Partition <n>)` jobs) with
job logs in the real formats: `actions/checkout` lines, `go test -v` result
and package lines, and ExUnit dots, numbered failure blocks, summaries and
the retry of `run_tests_with_retry.sh`. Each seeded case lives in its own
commit:

- flaky by `same_commit` (two runs of the same tested commit), by
  `rerun_pass` (attempt 2 of the run passes) and, in ExUnit only, by
  `retry_pass` (the internal retry passes);
- deterministic failures: fail in every variant and every job of their
  commit; also a Go test that fails once per variant and is never run again
  in that commit (not flaky);
- variant-only failures: fail in every job of one variant of their commit
  and pass in the other variants;
- ignored: failures of a cancelled job and of a job with more than 20
  failures (`mass_failure`); a later attempt passes them, so they would be
  flaky if those jobs counted.

The truth is written here by hand, not computed by criba.
"""

import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent))

from criba import snapshot as snap  # noqa: E402

API = "https://api.github.com"
BOM = "﻿"
CHECKOUT_PIN = "de0fac2e4500dabe0009e67214ff5f5447ce83dd"

AUTH = "supabase/auth"
REALTIME = "supabase/realtime"
GO_MODULE = "github.com/supabase/auth"

WINDOW = ("2026-10-05T00:00:00Z", "2026-10-12T00:00:00Z")
BASE_TIME = datetime(2026, 10, 5, 6, 0, 0, tzinfo=timezone.utc)
REF_COMMITTED_AT = "2026-10-04T18:30:00Z"


# -- deterministic values ------------------------------------------------


def sha(label: str) -> str:
    return hashlib.sha1(label.encode("utf-8")).hexdigest()


def number(label: str, modulo: int) -> int:
    return int(sha(label)[:8], 16) % modulo


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def stamp(dt: datetime) -> str:
    """GitHub's log timestamp: 7 fractional digits and `Z`."""
    return dt.strftime("%Y-%m-%dT%H:%M:%S") + f".{dt.microsecond * 10:07d}Z"


def seconds(ms: int, digits: int) -> str:
    """`ms` as seconds with `digits` decimals (2 or 3), exact."""
    if digits == 2:
        cs = ms // 10
        return f"{cs // 100}.{cs % 100:02d}"
    return f"{ms // 1000}.{ms % 1000:03d}"


class Log:
    """Job log lines with increasing timestamps."""

    def __init__(self, start: datetime):
        self.now = start
        self.lines: list[str] = []

    def add(self, text: str = "", step_ms: int = 3) -> None:
        self.now += timedelta(milliseconds=step_ms)
        self.lines.append(f"{stamp(self.now)} {text}")

    def wait(self, ms: int) -> None:
        self.now += timedelta(milliseconds=ms)

    def data(self) -> bytes:
        return (BOM + "\n".join(self.lines) + "\n").encode("utf-8")


# -- changes ---------------------------------------------------------------


class Change:
    """A tested commit. A pull request tests a merge commit of `head` into
    `base`; a push tests `head` itself."""

    def __init__(self, repo: str, label: str, event: str, files: list[tuple[str, str]], pr: int | None = None):
        self.repo = repo
        self.label = label
        self.event = event
        self.head_sha = sha(f"{repo}:{label}:head")
        self.files = files
        self.pr = pr
        if event == "pull_request":
            self.base_sha = sha(f"{repo}:{label}:base")
            self.tested_sha = sha(f"{repo}:{label}:merge")
            self.branch = f"feature/{label}"
        else:
            self.base_sha = None
            self.tested_sha = self.head_sha
            self.branch = "master" if repo == AUTH else "main"

    def source(self) -> str:
        if self.base_sha:
            return f"{API}/repos/{self.repo}/compare/{self.base_sha}...{self.head_sha}"
        return f"{API}/repos/{self.repo}/commits/{self.tested_sha}"

    def obj(self) -> dict:
        files = [{"filename": f, "previous_filename": None, "status": s} for f, s in sorted(self.files)]
        return {
            "base_sha": self.base_sha,
            "files": files,
            "files_truncated": False,
            "head_sha": self.head_sha,
            "tested_sha": self.tested_sha,
        }


def checkout(log: Log, repo: str, change: Change) -> None:
    log.add(f"##[group]Run actions/checkout@{CHECKOUT_PIN}")
    log.add("with:")
    log.add(f"  repository: {repo}")
    log.add("  token: ***")
    log.add("##[endgroup]")
    log.add(f"Syncing repository: {repo}")
    log.add("##[group]Fetching the repository", 400)
    log.add(f"[command]/usr/bin/git -c protocol.version=2 fetch --no-tags --prune --no-recurse-submodules --depth=1 origin +{change.tested_sha}")
    log.add("##[endgroup]", 900)
    log.add("##[group]Checking out the ref")
    if change.event == "pull_request":
        log.add(f"[command]/usr/bin/git checkout --progress --force refs/remotes/pull/{change.pr}/merge")
        log.add(f"Note: switching to 'refs/remotes/pull/{change.pr}/merge'.")
        log.add(f"HEAD is now at {change.tested_sha[:7]} Merge {change.head_sha} into {change.base_sha}")
    else:
        log.add(f"[command]/usr/bin/git checkout --progress --force -B {change.branch} refs/remotes/origin/{change.branch}")
        log.add(f"Switched to a new branch '{change.branch}'")
    log.add("##[endgroup]")
    log.add("[command]/usr/bin/git log -1 --format=%H")
    log.add(change.tested_sha)


# -- Go (supabase/auth) ----------------------------------------------------

GO_VARIANTS = ("Postgres", "OrioleDB", "Multigres")

API_TESTS = [
    "TestAdminUserCreate",
    "TestAdminUserDelete",
    "TestAdminUserUpdate",
    "TestAdminListUsers",
    "TestSignupEmail",
    "TestSignupPhone",
    "TestLoginPassword",
    "TestLoginOTP",
    "TestLogout",
    "TestRecover",
    "TestVerifySignup",
    "TestVerifyRecovery",
    "TestInviteUser",
    "TestMagicLink",
    "TestReauthenticate",
    "TestUserUpdatePassword",
    "TestUserUpdateEmail",
    "TestSAMLMetadata",
    "TestSSOProviderCreate",
    "TestIdentityLink",
    "TestIdentityUnlink",
    "TestAnonymousSignIn",
    "TestRateLimitEmail",
    "TestTokenPKCE",
    "TestTokenRefreshConcurrent",
    "TestMFAEnroll",
    "TestMFAVerify",
]

# (package, [(test, [subtests])]); None: `[no test files]`. Packages run in
# this order (`-p 1`). A `***` subtest is printed masked, without duration.
GO_PACKAGES = [
    ("cmd", None),
    (
        "internal/api",
        [(t, []) for t in API_TESTS] + [("TestExtractBearerTokenCaseInsensitive", ["Bearer", "bearer", "***"])],
    ),
    ("internal/conf", [("TestLoadGlobal", []), ("TestPasswordRequiredCharacters", ["empty", "symbols"]), ("TestValidateSMTP", [])]),
    ("internal/hooks", [("TestHookTimeout", []), ("TestHookRetry", []), ("TestHookPayload", [])]),
    ("internal/models", [("TestFindUserByEmail", []), ("TestCreateUser", []), ("TestRefreshTokenRotation", []), ("TestFactorUpdate", [])]),
    ("internal/reloader", [("TestReloadConfig", []), ("TestWatchNotify", ["IsWatchable", "BrokenWatcher", "EndToEnd"])]),
]

GO_IMPORTS = {
    ".": ["cmd"],
    "cmd": ["internal/api", "internal/conf", "internal/reloader"],
    "internal/api": ["internal/conf", "internal/hooks", "internal/models"],
    "internal/conf": [],
    "internal/hooks": ["internal/conf"],
    "internal/models": ["internal/conf"],
    "internal/reloader": ["internal/conf"],
}


class GoJob:
    """Outcome of one Go test job: the full names that fail (a failing
    subtest also fails its parent), an optional mass failure of the
    `internal/api` package, and an optional cancellation after a package."""

    def __init__(self, fail: tuple[str, ...] = (), mass: tuple[str, ...] = (), cancel_after: str | None = None):
        self.fail = set(fail) | set(mass)
        for name in list(self.fail):
            if "/" in name:
                self.fail.add(name.split("/", 1)[0])
        self.mass = bool(mass)
        self.cancel_after = cancel_after

    @property
    def conclusion(self) -> str:
        if self.cancel_after:
            return "cancelled"
        return "failure" if self.fail else "success"


def _go_ms(label: str) -> int:
    return 10 * (1 + number(label, 140))


def go_log(start: datetime, change: Change, variant: str, job: GoJob) -> bytes:
    log = Log(start)
    log.add("Current runner version: '2.329.0'")
    log.add("##[group]Run '/setup.sh'", 200)
    log.add("##[endgroup]", 3000)
    checkout(log, AUTH, change)
    log.add("##[group]Run actions/setup-go@4b73464bb391d4059bd26b0524d20df3927bd417", 300)
    log.add("##[endgroup]", 2500)
    log.add("##[group]Run make migrate_dev", 200)
    log.add("##[endgroup]", 4000)
    log.add("##[group]Run go test ./... -p 1 -race -v -count=1", 100)
    log.add("##[endgroup]")
    log.wait(20_000)
    for package, tests in GO_PACKAGES:
        path = f"{GO_MODULE}/{package}"
        if tests is None:
            log.add(f"?   \t{path}\t[no test files]")
            continue
        total = 0
        package_failed = False
        for test, subtests in tests:
            log.add(f"=== RUN   {test}")
            for sub in subtests:
                log.add(f"=== RUN   {test}/{sub}")
            failed = test in job.fail
            if failed:
                package_failed = True
                if job.mass and test in API_TESTS:
                    log.add(f"    {package.rsplit('/', 1)[-1]}_test.go:41: failed to connect to `host=localhost user=supabase_auth_admin database=postgres`: dial error (dial tcp 127.0.0.1:5432: connect: connection refused)")
                else:
                    for sub in subtests or [None]:
                        if sub is None or f"{test}/{sub}" in job.fail:
                            log.add(f"    {package.rsplit('/', 1)[-1]}_test.go:{100 + number(test, 400)}: ")
                            log.add("        \tError Trace:\t" + f"/home/runner/_work/auth/auth/{package}/{package.rsplit('/', 1)[-1]}_test.go:{100 + number(test, 400)}")
                            log.add("        \tError:      \tExpected nil, but got: context.deadlineExceededError{}")
                            log.add(f"        \tTest:       \t{test}" + (f"/{sub}" if sub else ""))
            ms = 0 if job.mass and failed else _go_ms(f"{test}:{variant}")
            total += ms
            log.wait(ms)
            log.add(f"--- {'FAIL' if failed else 'PASS'}: {test} ({seconds(ms, 2)}s)")
            for sub in subtests:
                if sub == "***":
                    log.add(f"    --- PASS: {test}/***")
                    continue
                sub_failed = f"{test}/{sub}" in job.fail
                log.add(f"    --- {'FAIL' if sub_failed else 'PASS'}: {test}/{sub} ({seconds(_go_ms(test + sub) // 2, 2)}s)")
        log.add("FAIL" if package_failed else "PASS")
        duration = seconds(total + 1000 + number(path + variant, 900), 3)
        log.add(f"FAIL\t{path}\t{duration}s" if package_failed else f"ok  \t{path}\t{duration}s", 1000)
        if job.cancel_after == package:
            log.wait(5000)
            log.add("##[error]The operation was canceled.")
            log.add("Cleaning up orphan processes", 200)
            return log.data()
    if job.fail:
        log.add("FAIL")
        log.add("make: *** [Makefile:58: test] Error 1")
        log.add("##[error]Process completed with exit code 2.")
    log.add("Post job cleanup.", 500)
    log.add("Cleaning up orphan processes", 200)
    return log.data()


# -- ExUnit (supabase/realtime) ------------------------------------------

EX_VARIANTS = ("pg15", "pg17", "orioledb17")
PARTITIONS = 2
DOCTESTS = 1
EXCLUDED = 3
EXCLUDE_TAGS = "Excluding tags: [:failing, :requires_no_supautils_policy_grants, :skip_orioledb]"

CHANNEL_PARAMS = ("%{adapter: :phoenix}", "%{adapter: :gen_rpc}")

# test file -> (module, tests, parameter sets or None)
EX_FILES = {
    "test/realtime/gen_rpc_pub_sub_test.exs": (
        "Realtime.GenRpcPubSubTest",
        [
            "test regional broadcasting untagged broadcasts fan out across regions",
            "test regional broadcasting tagged broadcasts stay in their region",
            "test subscribe/2 joins the local group",
            "test unsubscribe/2 leaves the local group",
        ],
        None,
    ),
    "test/realtime/messages_test.exs": (
        "Realtime.MessagesTest",
        [
            "test replay/5 returns the messages after since",
            "test replay/5 respects the limit",
            "test delete_old_messages/1 deletes messages older than 72 hours",
            "test delete_old_messages/1 keeps recent messages",
        ],
        None,
    ),
    "test/realtime/presence_test.exs": (
        "Realtime.PresenceTest",
        [
            "test presence diff is broadcast after track",
            "test presence state is pushed on join",
            "test untrack removes the presence",
            "test track with metadata stores the metadata",
        ],
        None,
    ),
    "test/realtime/rate_counter_test.exs": (
        "Realtime.RateCounterTest",
        [f"test {f} {what}" for f in ("new/1", "get/1", "tick/1", "stop/1") for what in ("returns ok", "keeps the average", "emits telemetry")],
        None,
    ),
    "test/realtime/tenants/connect_test.exs": (
        "Realtime.Tenants.ConnectTest",
        [
            "test lookup_or_start_connection/1 starts replication",
            "test lookup_or_start_connection/1 returns the existing connection",
            "test shutdown/1 stops the connection",
            "test connect/1 fails on invalid credentials",
        ],
        None,
    ),
    "test/realtime_web/channels/realtime_channel_test.exs": (
        "RealtimeWeb.RealtimeChannelTest",
        [
            "test join with an expired token is rejected",
            "test join with a valid token is accepted",
            "test join with a missing tenant is rejected",
            "test broadcast reaches the other subscribers",
            "test presence track is acknowledged",
            "test postgres changes subscription is confirmed",
        ],
        CHANNEL_PARAMS,
    ),
}

EX_LIB = {
    "lib/realtime/gen_rpc/pub_sub.ex": ["Realtime.GenRpcPubSub"],
    "lib/realtime/messages.ex": ["Realtime.Messages"],
    "lib/realtime/presence.ex": ["Realtime.Presence"],
    "lib/realtime/rate_counter.ex": ["Realtime.RateCounter"],
    "lib/realtime/tenants/connect.ex": ["Realtime.Tenants.Connect"],
    "lib/realtime_web/channels/realtime_channel.ex": ["RealtimeWeb.RealtimeChannel"],
}

EX_REFS = {
    "test/realtime/gen_rpc_pub_sub_test.exs": ["Realtime.GenRpcPubSub", "Realtime.GenRpcPubSubTest"],
    "test/realtime/messages_test.exs": ["Realtime.Messages", "Realtime.MessagesTest"],
    "test/realtime/presence_test.exs": ["Realtime.Presence", "Realtime.PresenceTest", "RealtimeWeb.RealtimeChannel"],
    "test/realtime/rate_counter_test.exs": ["Realtime.RateCounter", "Realtime.RateCounterTest"],
    "test/realtime/tenants/connect_test.exs": ["Realtime.Tenants.Connect", "Realtime.Tenants.ConnectTest"],
    "test/realtime_web/channels/realtime_channel_test.exs": [
        "Realtime.Presence",
        "RealtimeWeb.RealtimeChannel",
        "RealtimeWeb.RealtimeChannelTest",
    ],
}


def partition_of(path: str) -> int:
    """`mix test --partitions` deals the sorted test files round-robin."""
    return sorted(EX_FILES).index(path) % PARTITIONS + 1


def ex_cases(partition: int) -> list[tuple[str, str, str, str | None]]:
    """`(file, module, test, parameters)` of each test the partition runs."""
    out = []
    for path in sorted(EX_FILES):
        if partition_of(path) != partition:
            continue
        module, tests, params = EX_FILES[path]
        for test in tests:
            for p in params or (None,):
                out.append((path, module, test, p))
    return out


def ex_case(module: str, test: str, params: str | None = None) -> tuple[str, str, str, str | None]:
    for path, (mod, tests, _) in EX_FILES.items():
        if mod == module and test in tests:
            return (path, module, test, params)
    raise KeyError(f"{module} {test}")


class ExJob:
    """Outcome of one ExUnit test job: the cases that fail in attempt 1,
    whether the retry passes them (`retry` = `pass` or `fail`), and an
    optional cancellation right after the failures are printed."""

    def __init__(self, fail: tuple = (), retry: str = "fail", cancel: bool = False):
        self.fail = list(fail)
        self.retry = retry
        self.cancel = cancel

    @property
    def conclusion(self) -> str:
        if self.cancel:
            return "cancelled"
        if self.fail and self.retry == "fail":
            return "failure"
        return "success"


def _dots(n: int) -> str:
    return "\x1b[32m.\x1b[0m" * n


def _summary(tests: int, failures: int, doctests: int | None) -> str:
    color = "31" if failures else "32"
    head = f"{doctests} doctest{'s' if doctests != 1 else ''}, " if doctests is not None else ""
    text = f"{head}{tests} test{'s' if tests != 1 else ''}, {failures} failure{'s' if failures != 1 else ''}"
    if doctests is not None:
        text += f" ({EXCLUDED} excluded)"
    return f"\x1b[{color}m{text}\x1b[0m"


def _failure_block(log: Log, n: int, case: tuple) -> None:
    path, module, test, params = case
    line = 20 + number(module + test, 300)
    log.add("")
    log.add(f"  {n}) {test} ({module})")
    if params is not None:
        log.add(f"     Parameters: {params}")
    log.add(f"     \x1b[1m\x1b[30m{path}:{line}\x1b[0m")
    log.add("     \x1b[31mAssertion with == failed\x1b[0m")
    log.add("     \x1b[36mcode:  \x1b[0massert {:ok, _} = result")
    log.add("     \x1b[36mstacktrace:\x1b[0m")
    log.add(f"       {path}:{line + 6}: (test)")
    log.add("")


def _ex_attempt(log: Log, seed_label: str, passing: int, failing: list, doctests: int | None, cancel: bool = False) -> None:
    log.add(f"Running ExUnit with seed: {number(seed_label, 1_000_000)}, max_cases: 4", 500)
    log.add(EXCLUDE_TAGS)
    log.add("")
    first = passing // 2
    log.wait(20_000)
    if first:
        log.add(_dots(first))
    for n, case in enumerate(failing, 1):
        _failure_block(log, n, case)
    if cancel:
        log.wait(15_000)
        log.add("##[error]The operation was canceled.")
        return
    log.wait(40_000)
    if passing - first:
        log.add(_dots(passing - first))
    log.add("")
    elapsed = 60_000 + 100 * number(seed_label + "t", 900) if doctests is not None else 400 + 100 * len(failing)
    log.add(f"Finished in {elapsed // 1000}.{elapsed % 1000 // 100} seconds ({elapsed // 8000}.{elapsed // 800 % 10}s async, {elapsed * 7 // 8000}.{elapsed * 7 // 800 % 10}s sync)")
    log.add(_summary(passing + len(failing), len(failing), doctests))


def ex_log(start: datetime, change: Change, variant: str, partition: int, job: ExJob, label: str) -> bytes:
    log = Log(start)
    log.add("Current runner version: '2.329.0'")
    checkout(log, REALTIME, change)
    log.add(f'##[group]Run .github/scripts/db_images.sh POSTGRES_IMAGE={variant} TENANT_DB_IMAGE= >> "$GITHUB_ENV"', 300)
    log.add("##[endgroup]")
    log.add("##[group]Run mix deps.get", 200)
    log.add("##[endgroup]", 9000)
    log.add(f"##[group]Run ./run_tests_with_retry.sh --partitions {PARTITIONS}", 300)
    log.add("##[endgroup]")
    log.add("[info] == Running 20210706140551 Realtime.Repo.Migrations.CreateTenants.change/0 forward", 2000)
    log.add("[test_helper.exs] Time to start tests: 60 ms", 500)
    cases = ex_cases(partition)
    passing = len(cases) - len(job.fail)
    _ex_attempt(log, f"{label}:1", passing, job.fail, DOCTESTS, job.cancel)
    if job.cancel:
        log.add("Cleaning up orphan processes", 300)
        return log.data()
    if job.fail:
        log.add("[os_mon] memory supervisor port (memsup): Erlang has closed", 1000)
        log.add("##[warning]Tests failed, retrying only the failed tests once", 200)
        if job.retry == "pass":
            _ex_attempt(log, f"{label}:2", len(job.fail), [], None)
            log.add("[os_mon] memory supervisor port (memsup): Erlang has closed", 1000)
            log.add("Retry passed - the original failure was a flake, reporting it", 200)
        else:
            _ex_attempt(log, f"{label}:2", 0, job.fail, None)
            log.add("[os_mon] memory supervisor port (memsup): Erlang has closed", 1000)
            log.add("##[error]Retry also failed with exit code 2 - genuine failure", 200)
            log.add("##[error]Process completed with exit code 2.")
    log.add("Post job cleanup.", 500)
    log.add("Cleaning up orphan processes", 200)
    return log.data()


# -- runs, attempts and jobs -----------------------------------------------


class Repo:
    def __init__(self, name: str, workflow: str, run_base: int, job_base: int, extra_job: str):
        self.name = name
        self.slug = name.replace("/", "__")
        self.workflow = workflow
        self.next_run = run_base
        self.next_job = job_base
        self.extra_job = extra_job
        self.run_number = 100
        self.changes: dict[str, Change] = {}

    def run_id(self) -> int:
        self.next_run += 1
        return self.next_run

    def job_id(self) -> int:
        self.next_job += 1
        return self.next_job


def _job_obj(repo: Repo, run_id: int, attempt: int, job_id: int, name: str, change: Change,
             started: datetime, completed: datetime, conclusion: str) -> dict:
    return {
        "completed_at": iso(completed),
        "conclusion": conclusion,
        "created_at": iso(started - timedelta(seconds=4)),
        "head_branch": change.branch,
        "head_sha": change.head_sha,
        "html_url": f"https://github.com/{repo.name}/actions/runs/{run_id}/job/{job_id}",
        "id": job_id,
        "labels": ["blacksmith-4vcpu-ubuntu-2404"],
        "name": name,
        "run_attempt": attempt,
        "run_id": run_id,
        "run_url": f"{API}/repos/{repo.name}/actions/runs/{run_id}",
        "started_at": iso(started),
        "status": "completed",
        "url": f"{API}/repos/{repo.name}/actions/jobs/{job_id}",
        "workflow_name": "Test" if repo.name == AUTH else "Tests",
    }


def _run_conclusion(jobs: list[dict]) -> str:
    conclusions = {j["conclusion"] for j in jobs}
    if "failure" in conclusions:
        return "failure"
    if "cancelled" in conclusions:
        return "cancelled"
    return "success"


def add_run(store: snap.Snapshot, repo: Repo, change: Change, slot: int, attempts: list[dict]) -> None:
    """Store a run of `change` created at hour slot `slot`.

    `attempts[n]` maps a test job name to its outcome (`GoJob` or `ExJob`)
    for the jobs executed in attempt `n + 1`. Attempt 1 must list every
    test job; a later attempt re-executes the jobs it lists and carries the
    others over from the previous attempt (copied with a new id and their
    old times, so they started before the attempt did, and without a log).
    """
    repo.changes[change.tested_sha] = change
    run_id = repo.run_id()
    repo.run_number += 1
    created = BASE_TIME + timedelta(hours=3 * slot)
    previous: dict[str, dict] = {}
    for n, outcomes in enumerate(attempts, 1):
        run_started = created + timedelta(hours=n - 1)
        jobs = []
        for k, name in enumerate(attempts[0]):
            outcome = outcomes.get(name)
            if outcome is None:
                copy_id = repo.job_id()
                jobs.append(
                    dict(
                        previous[name],
                        html_url=f"https://github.com/{repo.name}/actions/runs/{run_id}/job/{copy_id}",
                        id=copy_id,
                        run_attempt=n,
                        url=f"{API}/repos/{repo.name}/actions/jobs/{copy_id}",
                    )
                )
                continue
            job_id = repo.job_id()
            started = run_started + timedelta(seconds=6 + k)
            label = f"{repo.name}:{run_id}:{n}:{name}"
            if outcome == "extra":
                data = None
                conclusion = "success"
            elif isinstance(outcome, GoJob):
                variant = name.split(" / ", 1)[1]
                data = go_log(started + timedelta(seconds=1), change, variant.lower(), outcome)
                conclusion = outcome.conclusion
            else:
                variant, partition = name[len("Tests ("):-1].split(" - Partition ")
                data = ex_log(started + timedelta(seconds=1), change, variant, int(partition), outcome, label)
                conclusion = outcome.conclusion
            completed = started + timedelta(seconds=180 + number(label, 120))
            jobs.append(_job_obj(repo, run_id, n, job_id, name, change, started, completed, conclusion))
            if data is not None:
                key = snap.log_key(repo.slug, job_id)
                store.put_log(key, repo.name, f"{API}/repos/{repo.name}/actions/jobs/{job_id}/logs", data)
        previous = {j["name"]: j for j in jobs}
        updated = max(j["completed_at"] for j in jobs)
        run = {
            "conclusion": _run_conclusion(jobs),
            "created_at": iso(created),
            "display_title": f"{change.label}",
            "event": change.event,
            "head_branch": change.branch,
            "head_sha": change.head_sha,
            "html_url": f"https://github.com/{repo.name}/actions/runs/{run_id}",
            "id": run_id,
            "name": "Test" if repo.name == AUTH else "Tests",
            "path": f".github/workflows/{repo.workflow}",
            "previous_attempt_url": f"{API}/repos/{repo.name}/actions/runs/{run_id}/attempts/{n - 1}" if n > 1 else None,
            "pull_requests": [{"number": change.pr}] if change.pr else [],
            "run_attempt": n,
            "run_number": repo.run_number,
            "run_started_at": iso(run_started),
            "status": "completed",
            "updated_at": updated,
            "url": f"{API}/repos/{repo.name}/actions/runs/{run_id}",
        }
        base = f"{API}/repos/{repo.name}/actions/runs/{run_id}/attempts/{n}"
        store.put_json(snap.run_key(repo.slug, run_id, n), repo.name, base, run)
        store.put_json(snap.jobs_key(repo.slug, run_id, n), repo.name, f"{base}/jobs?per_page=100",
                       {"jobs": sorted(jobs, key=lambda j: j["id"]), "total_count": len(jobs)})


# -- seeded history ----------------------------------------------------------


def identity(repo: str, unit: str, name: str, subtest: str | None, variant: str) -> dict:
    return {"name": name, "repo": repo, "subtest": subtest, "unit": unit, "variant": variant}


def go_identity(package: str, name: str, variant: str) -> dict:
    subtest = name.split("/", 1)[1] if "/" in name else None
    return identity(AUTH, package, name, subtest, variant)


def ex_identity(case: tuple, variant: str) -> dict:
    path, module, test, params = case
    return identity(REALTIME, path, f"{module} {test}", params, variant)


def go_all(**special: GoJob) -> dict:
    """Attempt 1 of a Go run: every variant passes unless given."""
    return {f"Test / {v}": special.get(v, GoJob()) for v in GO_VARIANTS}


def ex_name(variant: str, partition: int) -> str:
    return f"Tests ({variant} - Partition {partition})"


def ex_all(special: dict[str, ExJob] | None = None) -> dict:
    """Attempt 1 of an ExUnit run: every job passes unless given."""
    special = special or {}
    jobs = {}
    for v in EX_VARIANTS:
        for p in range(1, PARTITIONS + 1):
            jobs[ex_name(v, p)] = special.get(ex_name(v, p), ExJob())
    return jobs


def _attempt1(jobs: dict, extra: str) -> dict:
    """Attempt 1 with the repository's non-test job, which has no log."""
    return jobs | {extra: "extra"}


def build_auth(store: snap.Snapshot, seeded: dict) -> Repo:
    repo = Repo(AUTH, "test.yml", 30_000_000_000, 70_000_000_000, "CRAP Report")
    x = repo.extra_job

    def a1(**special):
        return _attempt1(go_all(**special), x)

    def ch(label, event, files, pr=None):
        return Change(AUTH, label, event, files, pr)

    # Clean history.
    add_run(store, repo, ch("go-clean-1", "push", [("internal/api/signup.go", "modified")]), 0, [a1()])
    add_run(store, repo, ch("go-clean-2", "pull_request", [("README.md", "modified")], pr=2101), 1, [a1()])

    # Flaky by same_commit: two runs of the same merge commit; the first
    # fails TestWatchNotify/EndToEnd (and so its parent) on OrioleDB.
    same = ch("go-same-commit", "pull_request", [("internal/reloader/reloader.go", "modified")], pr=2102)
    add_run(store, repo, same, 2, [a1(OrioleDB=GoJob(fail=("TestWatchNotify/EndToEnd",)))])
    add_run(store, repo, same, 3, [a1()])
    seeded["flaky"] += [
        go_identity("internal/reloader", "TestWatchNotify", "orioledb"),
        go_identity("internal/reloader", "TestWatchNotify/EndToEnd", "orioledb"),
    ]

    # Flaky by rerun_pass: attempt 2 re-executes the failed Postgres job.
    rerun = ch("go-rerun-pass", "push", [("internal/api/token.go", "modified")])
    add_run(store, repo, rerun, 4, [
        a1(Postgres=GoJob(fail=("TestTokenRefreshConcurrent",))),
        {"Test / Postgres": GoJob()},
    ])
    seeded["flaky"].append(go_identity("internal/api", "TestTokenRefreshConcurrent", "postgres"))

    # Deterministic: fails in every variant, again in the re-run.
    det = ch("go-deterministic", "pull_request", [("internal/models/user.go", "modified")], pr=2103)
    failing = GoJob(fail=("TestFindUserByEmail",))
    add_run(store, repo, det, 5, [
        a1(Postgres=failing, OrioleDB=failing, Multigres=failing),
        {f"Test / {v}": failing for v in GO_VARIANTS},
    ])
    seeded["deterministic"] += [go_identity("internal/models", "TestFindUserByEmail", v.lower()) for v in GO_VARIANTS]

    # Fails once per variant and is never run again in that commit.
    once = ch("go-fails-once", "push", [("internal/conf/configuration.go", "modified")])
    failing = GoJob(fail=("TestLoadGlobal",))
    add_run(store, repo, once, 6, [a1(Postgres=failing, OrioleDB=failing, Multigres=failing)])
    seeded["deterministic"] += [go_identity("internal/conf", "TestLoadGlobal", v.lower()) for v in GO_VARIANTS]

    # Variant only: Multigres fails, also in the re-run; the others pass.
    var = ch("go-variant-only", "pull_request", [("internal/api/mfa.go", "modified")], pr=2104)
    add_run(store, repo, var, 7, [
        a1(Multigres=GoJob(fail=("TestMFAVerify",))),
        {"Test / Multigres": GoJob(fail=("TestMFAVerify",))},
    ])
    seeded["variant_only"].append(go_identity("internal/api", "TestMFAVerify", "multigres"))

    # Mass failure: 22 top-level failures on Postgres; the re-run passes.
    mass = [t for t in API_TESTS if t not in ("TestTokenRefreshConcurrent", "TestMFAVerify")][:22]
    add_run(store, repo, ch("go-mass-failure", "push", [("internal/api/admin.go", "modified")]), 8, [
        a1(Postgres=GoJob(mass=tuple(mass))),
        {"Test / Postgres": GoJob()},
    ])
    seeded["ignored"] += [go_identity("internal/api", t, "postgres") for t in mass]

    # Cancelled: OrioleDB prints a failure of internal/hooks and is
    # cancelled; the re-run passes.
    add_run(store, repo, ch("go-cancelled", "pull_request", [("internal/hooks/hooks.go", "modified")], pr=2105), 9, [
        a1(OrioleDB=GoJob(fail=("TestHookTimeout",), cancel_after="internal/hooks")),
        {"Test / OrioleDB": GoJob()},
    ])
    seeded["ignored"].append(go_identity("internal/hooks", "TestHookTimeout", "orioledb"))

    add_run(store, repo, ch("go-clean-3", "push", [("go.mod", "modified"), ("go.sum", "modified")]), 10, [a1()])
    return repo


def build_realtime(store: snap.Snapshot, seeded: dict) -> Repo:
    repo = Repo(REALTIME, "tests.yml", 31_000_000_000, 71_000_000_000, "Asset Tests")
    x = repo.extra_job

    def a1(special=None):
        return _attempt1(ex_all(special), x)

    def ch(label, event, files, pr=None):
        return Change(REALTIME, label, event, files, pr)

    def job(case_list, variant):
        return ex_name(variant, partition_of(case_list[0][0]))

    add_run(store, repo, ch("ex-clean-1", "push", [("lib/realtime/rate_counter.ex", "modified")]), 0, [a1()])
    add_run(store, repo, ch("ex-clean-2", "pull_request", [("README.md", "modified")], pr=1601), 1, [a1()])

    # Flaky by retry_pass: the internal retry passes.
    case = ex_case("Realtime.GenRpcPubSubTest", "test regional broadcasting untagged broadcasts fan out across regions")
    add_run(store, repo, ch("ex-retry-pass", "push", [("lib/realtime/gen_rpc/pub_sub.ex", "modified")]), 2, [
        a1({job([case], "orioledb17"): ExJob(fail=(case,), retry="pass")}),
    ])
    seeded["flaky"].append(ex_identity(case, "orioledb17"))

    # Flaky by rerun_pass: retry fails, attempt 2 of the run passes.
    case = ex_case("Realtime.PresenceTest", "test presence diff is broadcast after track")
    name = job([case], "pg15")
    add_run(store, repo, ch("ex-rerun-pass", "pull_request", [("lib/realtime/presence.ex", "modified")], pr=1602), 3, [
        a1({name: ExJob(fail=(case,))}),
        {name: ExJob()},
    ])
    seeded["flaky"].append(ex_identity(case, "pg15"))

    # Flaky by same_commit: two runs of the same merge commit.
    case = ex_case("RealtimeWeb.RealtimeChannelTest", "test join with an expired token is rejected", CHANNEL_PARAMS[1])
    same = ch("ex-same-commit", "pull_request", [("lib/realtime_web/channels/realtime_channel.ex", "modified")], pr=1603)
    add_run(store, repo, same, 4, [a1({job([case], "pg17"): ExJob(fail=(case,))})])
    add_run(store, repo, same, 5, [a1()])
    seeded["flaky"].append(ex_identity(case, "pg17"))

    # Deterministic: fails in every variant, in the retry and in the re-run.
    case = ex_case("Realtime.MessagesTest", "test delete_old_messages/1 deletes messages older than 72 hours")
    failing = {job([case], v): ExJob(fail=(case,)) for v in EX_VARIANTS}
    add_run(store, repo, ch("ex-deterministic", "push", [("lib/realtime/messages.ex", "modified")]), 6, [
        a1(failing),
        {k: ExJob(fail=(case,)) for k in failing},
    ])
    seeded["deterministic"] += [ex_identity(case, v) for v in EX_VARIANTS]

    # Variant only: orioledb17 fails (retry too); the other variants pass.
    case = ex_case("Realtime.Tenants.ConnectTest", "test lookup_or_start_connection/1 starts replication")
    add_run(store, repo, ch("ex-variant-only", "pull_request", [("lib/realtime/tenants/connect.ex", "modified")], pr=1604), 7, [
        a1({job([case], "orioledb17"): ExJob(fail=(case,))}),
    ])
    seeded["variant_only"].append(ex_identity(case, "orioledb17"))

    # Mass failure: 22 failures in pg15 partition 2; the retry passes them.
    seeded_names = {(i["unit"], i["name"]) for k in seeded for i in seeded[k] if i["repo"] == REALTIME}
    mass = [c for c in ex_cases(2) if (c[0], f"{c[1]} {c[2]}") not in seeded_names
            and c[1] in ("Realtime.RateCounterTest", "RealtimeWeb.RealtimeChannelTest")][:22]
    add_run(store, repo, ch("ex-mass-failure", "push", [("lib/realtime/rate_counter.ex", "modified")]), 8, [
        a1({ex_name("pg15", 2): ExJob(fail=tuple(mass), retry="pass")}),
    ])
    seeded["ignored"] += [ex_identity(c, "pg15") for c in mass]

    # Cancelled: pg17 partition 1 prints a failure and is cancelled; the
    # re-run passes.
    case = ex_case("Realtime.PresenceTest", "test track with metadata stores the metadata")
    name = job([case], "pg17")
    add_run(store, repo, ch("ex-cancelled", "pull_request", [("lib/realtime/presence.ex", "modified")], pr=1605), 9, [
        a1({name: ExJob(fail=(case,), cancel=True)}),
        {name: ExJob()},
    ])
    seeded["ignored"].append(ex_identity(case, "pg17"))

    add_run(store, repo, ch("ex-clean-3", "push", [("mix.lock", "modified")]), 10, [a1()])
    return repo


# -- reference trees -------------------------------------------------------


def auth_tree(ref_sha: str) -> dict:
    files = {"go.mod", "go.sum", "Makefile", "README.md", "main.go", "migrations/00_init_auth_schema.up.sql"}
    for package, tests in GO_PACKAGES:
        leaf = package.rsplit("/", 1)[-1]
        files.add(f"{package}/{leaf}.go")
        if tests is not None:
            files.add(f"{package}/{leaf}_test.go")
    files |= {"internal/api/signup.go", "internal/api/token.go", "internal/api/mfa.go", "internal/api/admin.go",
              "internal/models/user.go", "internal/reloader/reloader.go", "internal/conf/configuration.go",
              "internal/hooks/hooks.go"}
    return {
        "committed_at": REF_COMMITTED_AT,
        "ex_defs": {},
        "ex_refs": {},
        "files": sorted(files),
        "go_imports": {d: sorted(deps) for d, deps in sorted(GO_IMPORTS.items())},
        "ref_sha": ref_sha,
    }


def realtime_tree(ref_sha: str) -> dict:
    files = set(EX_FILES) | set(EX_LIB) | {"mix.exs", "mix.lock", "README.md", "test/test_helper.exs",
                                           "config/test.exs", "run_tests_with_retry.sh"}
    return {
        "committed_at": REF_COMMITTED_AT,
        "ex_defs": {k: sorted(v) for k, v in sorted(EX_LIB.items())},
        "ex_refs": {k: sorted(v) for k, v in sorted(EX_REFS.items())},
        "files": sorted(files),
        "go_imports": {},
        "ref_sha": ref_sha,
    }


# -- main --------------------------------------------------------------------


def _identity_key(i: dict) -> tuple:
    return (i["repo"], i["unit"], i["name"], i["subtest"] is not None, i["subtest"] or "", i["variant"])


def generate(out: Path) -> None:
    """Write `out/snapshot/` and `out/seeded.json`. An existing
    `out/snapshot/` holding a snapshot is replaced."""
    target = out / "snapshot"
    if target.exists():
        if not (target / snap.MANIFEST).exists() and any(target.iterdir()):
            raise SystemExit(f"{target}: not empty and not a snapshot; refusing to replace it")
        shutil.rmtree(target)
    store = snap.Snapshot(target)
    seeded: dict[str, list] = {"deterministic": [], "flaky": [], "ignored": [], "variant_only": []}

    for repo, build, tree in ((AUTH, build_auth, auth_tree), (REALTIME, build_realtime, realtime_tree)):
        ref_sha = sha(f"{repo}:reference")
        built = build(store, seeded)
        store.put_json(snap.tree_key(built.slug, ref_sha), repo, f"{API}/repos/{repo}/tarball/{ref_sha}", tree(ref_sha))
        for tested_sha in sorted(built.changes):
            change = built.changes[tested_sha]
            store.put_json(snap.changes_key(built.slug, tested_sha), repo, change.source(), change.obj())
        store.set_repo(repo, WINDOW[0], WINDOW[1], ref_sha)
    store.save(finished_download=True)

    for key in seeded:
        seeded[key] = sorted(seeded[key], key=_identity_key)
    snap.write_json(out / "seeded.json", seeded)


def main(argv: list[str]) -> int:
    if len(argv) > 1:
        print("usage: generate.py [OUT]", file=sys.stderr)
        return 2
    generate(Path(argv[0]) if argv else HERE)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
