"""Normalized model of a snapshot (CONTRACT §7).

The snapshot is read only through its manifest; every object opened is
checked against its SHA-256 (`Snapshot.read_bytes`). `criba.toml` says which
jobs are test jobs and gives their variant and partition.

- Each log is parsed in its reduced form (`freeze.reduce_log`, §5.4), so a
  full snapshot and its `freeze` copy give the same model; `log_line` is
  the 1-based line of the reduced log, which is the stored log of a frozen
  snapshot.
- `tested_sha`, `head_sha` and `base_sha` come from the log (§6); without
  a log, from the attempt's `head_sha`.
- Job flags: `carried_over` (started before its attempt; no log is
  expected), `cancelled`, `no_log` (no log object and not carried over),
  and the parser's `no_test_results`, `truncated`, `mass_failure`,
  `retry_inconclusive`. Records of flagged jobs are written too; only
  usable jobs count as observations downstream.
- ExUnit passes inferred between jobs (§8.2): for each identity that fails
  in a usable job, every other usable job with the same `(repo, tested_sha,
  variant, partition)` whose attempt 1 has a summary and does not name the
  identity gets a `pass`, `retry_attempt` 1, `inferred`, at its summary line.
- `packages.jsonl`: each Go package line (`ok`/`FAIL <pkg> <s>s`) of each
  job with its unit, result, duration and line; the replay (§13) reads the
  package durations from here.
- A change is `(repo, tested_sha)` of the executed, not carried over test
  jobs; `t` is the earliest `created_at` of its runs and `event` that of the
  earliest run. Without a `changes/` object its files are unknown: `files`
  is empty and `files_truncated` is true.
"""

import re
from datetime import timedelta
from pathlib import Path

from criba import snapshot as snap
from criba.checkout import tested_change
from criba.config import RepoConfig, load_config
from criba.download import is_carried_over, is_executed, parse_time
from criba.freeze import reduce_log
from criba.parse_exunit import parse_exunit_log
from criba.parse_go import parse_go_log

FILES = ("runs.jsonl", "jobs.jsonl", "results.jsonl", "packages.jsonl", "changes.jsonl", "tree.json", "snapshot.json")

# Flags that make a job not usable (§7); `retry_inconclusive` is not one.
UNUSABLE = frozenset({"carried_over", "cancelled", "no_log", "no_test_results", "truncated", "mass_failure"})

_ATTEMPT_FILE = re.compile(r"^(\d+)-(\d+)\.json$")
_MS = timedelta(milliseconds=1)


class NormalizeError(Exception):
    pass


def is_usable(job: dict) -> bool:
    return not UNUSABLE.intersection(job["flags"])


def _ms_between(start: str | None, end: str | None) -> int | None:
    if not start or not end:
        return None
    return (parse_time(end) - parse_time(start)) // _MS


def _subtest_key(subtest: str | None) -> tuple:
    return (subtest is not None, subtest or "")


def _result_order(r: dict) -> tuple:
    return (
        r["repo"],
        r["run_id"],
        r["run_attempt"],
        r["job_id"],
        r["log_line"],
        r["name"],
        _subtest_key(r["subtest"]),
        r["retry_attempt"],
        r["result"],
        r["inferred"],
        r["unit"],
    )


def _identity_order(identity: tuple) -> tuple:
    unit, name, subtest = identity
    return (unit, name, _subtest_key(subtest))


def _attempts(store: snap.Snapshot) -> list[tuple[str, int, int, str]]:
    """`(repo, run_id, run_attempt, key)` of each run object, sorted."""
    out = []
    for key, entry in store.objects.items():
        if entry["kind"] != "run":
            continue
        m = _ATTEMPT_FILE.match(key.rsplit("/", 1)[1])
        if not m:
            raise NormalizeError(f"{key}: run object is not named <run_id>-<attempt>.json")
        out.append((entry["repo"], int(m.group(1)), int(m.group(2)), key))
    return sorted(out)


class _Normalizer:
    def __init__(self, store: snap.Snapshot, config: dict[str, RepoConfig]):
        self.store = store
        self.config = config
        self.runs: list[dict] = []
        self.jobs: list[dict] = []
        self.results: list[dict] = []
        self.intern = snap.interner()  # results share their repeated strings
        self.packages: list[dict] = []
        self.trees: dict[str, dict | None] = {}
        self.summary_lines: dict[tuple[str, int], int] = {}  # (repo, job_id) -> line
        self.change_jobs: list[dict] = []  # jobs that define changes

    def repo(self, name: str) -> RepoConfig:
        cfg = self.config.get(name)
        if cfg is None:
            raise NormalizeError(f"{name}: repository of the snapshot is not in criba.toml")
        return cfg

    def load_trees(self) -> None:
        for name in sorted(self.store.repos):
            cfg = self.repo(name)
            ref_sha = self.store.repos[name].get("ref_sha")
            key = snap.tree_key(cfg.slug, ref_sha) if ref_sha else None
            self.trees[name] = self.store.read_json(key) if key and self.store.has(key) else None

    def attempt(self, repo: str, run_id: int, run_attempt: int, key: str) -> None:
        cfg = self.repo(repo)
        attempt = self.store.read_json(key)
        self.runs.append(
            {
                "conclusion": attempt.get("conclusion"),
                "created_at": attempt.get("created_at"),
                "event": attempt.get("event"),
                "head_branch": attempt.get("head_branch"),
                "head_sha": attempt.get("head_sha"),
                "repo": repo,
                "run_attempt": run_attempt,
                "run_id": run_id,
                "run_started_at": attempt.get("run_started_at"),
            }
        )
        jobs_key = snap.jobs_key(cfg.slug, run_id, run_attempt)
        if not self.store.has(jobs_key):
            return
        jobs = self.store.read_json(jobs_key).get("jobs") or []
        for job in sorted(jobs, key=lambda j: j["id"]):
            match = cfg.match_job(job.get("name") or "")
            if match is not None:
                self.job(cfg, run_id, run_attempt, attempt, job, match)

    def job(self, cfg: RepoConfig, run_id: int, run_attempt: int, attempt: dict, job: dict, match: dict) -> None:
        flags = set()
        text = None
        carried = is_carried_over(job, attempt)
        if carried:
            flags.add("carried_over")
        else:
            key = snap.log_key(cfg.slug, job["id"])
            if self.store.has(key):
                text = reduce_log(self.store.read_log(key))
            else:
                flags.add("no_log")
        if job.get("conclusion") == "cancelled":
            flags.add("cancelled")

        variant, partition = match["variant"], match["partition"]
        change = tested_change(text, attempt.get("head_sha"))
        summary = retry_ms = None
        records: list[dict] = []
        if text is not None:
            if cfg.language == "go":
                parsed = parse_go_log(text, variant, cfg.go_module, partition)
                for package in parsed.packages:
                    self.packages.append(
                        dict(package, job_id=job["id"], repo=cfg.name, run_attempt=run_attempt, run_id=run_id)
                    )
            else:
                parsed = parse_exunit_log(text, variant, partition, self.trees.get(cfg.name))
                summary, retry_ms = parsed.summary, parsed.retry_ms
                if parsed.summary_line is not None:
                    self.summary_lines[(cfg.name, job["id"])] = parsed.summary_line
            flags.update(parsed.flags)
            records = parsed.results

        record = {
            "base_sha": change["base_sha"],
            "completed_at": job.get("completed_at"),
            "conclusion": job.get("conclusion"),
            "duration_ms": _ms_between(job.get("started_at"), job.get("completed_at")),
            "flags": sorted(flags),
            "head_sha": change["head_sha"],
            "job_id": job["id"],
            "name": job.get("name"),
            "partition": partition,
            "repo": cfg.name,
            "retry_ms": retry_ms,
            "run_attempt": run_attempt,
            "run_id": run_id,
            "started_at": job.get("started_at"),
            "summary": summary,
            "tested_sha": change["tested_sha"],
            "variant": variant,
        }
        self.jobs.append(record)
        for r in records:
            self.results.append(
                snap.intern_row(
                    dict(
                        r,
                        job_id=job["id"],
                        repo=cfg.name,
                        run_attempt=run_attempt,
                        run_id=run_id,
                        tested_sha=change["tested_sha"],
                    ),
                    self.intern,
                )
            )
        if not carried and is_executed(job) and change["tested_sha"]:
            self.change_jobs.append(record)

    def infer_between_jobs(self) -> None:
        """Passes inferred between usable ExUnit jobs of the same commit,
        variant and partition (§8.2)."""
        exunit = {name for name, cfg in self.config.items() if cfg.language == "exunit"}
        named: dict[tuple[str, int], set] = {}
        failed: dict[tuple[str, int], set] = {}
        for r in self.results:
            if r["repo"] not in exunit:
                continue
            key = (r["repo"], r["job_id"])
            identity = (r["unit"], r["name"], r["subtest"])
            named.setdefault(key, set()).add(identity)
            if r["result"] == "fail":
                failed.setdefault(key, set()).add(identity)

        groups: dict[tuple, list[dict]] = {}
        for job in self.jobs:
            if job["repo"] in exunit and is_usable(job):
                trio = (job["repo"], job["tested_sha"], job["variant"], job["partition"])
                groups.setdefault(trio, []).append(job)

        inferred = []
        for trio in sorted(groups, key=lambda t: (t[0], t[1] or "", t[2] or "", t[3] if t[3] is not None else -1)):
            members = groups[trio]
            failing = set()
            for job in members:
                failing |= failed.get((job["repo"], job["job_id"]), set())
            for job in members:
                key = (job["repo"], job["job_id"])
                line = self.summary_lines.get(key)
                if job["summary"] is None or line is None:
                    continue
                for unit, name, subtest in sorted(failing - named.get(key, set()), key=_identity_order):
                    inferred.append(
                        snap.intern_row(
                            {
                                "duration_ms": None,
                                "inferred": True,
                                "job_id": job["job_id"],
                                "log_line": line,
                                "name": name,
                                "partition": job["partition"],
                                "repo": job["repo"],
                                "result": "pass",
                                "retry_attempt": 1,
                                "run_attempt": job["run_attempt"],
                                "run_id": job["run_id"],
                                "subtest": subtest,
                                "tested_sha": job["tested_sha"],
                                "unit": unit,
                                "variant": job["variant"],
                            },
                            self.intern,
                        )
                    )
        self.results.extend(inferred)

    def changes(self) -> list[dict]:
        created: dict[tuple[str, int], tuple] = {}
        events: dict[tuple[str, int], str | None] = {}
        for run in self.runs:
            if not run["created_at"]:
                continue
            key = (run["repo"], run["run_id"])
            stamp = (parse_time(run["created_at"]), run["created_at"])
            if key not in created or stamp < created[key]:
                created[key] = stamp
                events[key] = run["event"]

        grouped: dict[tuple[str, str], list[dict]] = {}
        for job in self.change_jobs:
            grouped.setdefault((job["repo"], job["tested_sha"]), []).append(job)

        out = []
        for (repo, tested_sha), jobs in grouped.items():
            run_ids = sorted({j["run_id"] for j in jobs})
            dated = sorted((created[(repo, r)], r) for r in run_ids if (repo, r) in created)
            if not dated:
                raise NormalizeError(f"{repo}: change {tested_sha} has no run with created_at")
            (_, t), first_run = dated[0]
            first = jobs[0]
            obj = None
            key = snap.changes_key(self.repo(repo).slug, tested_sha)
            if self.store.has(key):
                obj = self.store.read_json(key)
            out.append(
                {
                    "base_sha": first["base_sha"],
                    "event": events[(repo, first_run)],
                    "files": sorted(obj.get("files") or [], key=lambda f: f["filename"]) if obj is not None else [],
                    "files_truncated": bool(obj.get("files_truncated")) if obj is not None else True,
                    "head_sha": first["head_sha"],
                    "repo": repo,
                    "run_ids": run_ids,
                    "t": t,
                    "tested_sha": tested_sha,
                }
            )
        out.sort(key=lambda c: (parse_time(c["t"]), c["repo"], c["tested_sha"]))
        return out


def normalize(snapshot_dir: Path | str, out_dir: Path | str, config: dict[str, RepoConfig] | None = None) -> dict:
    """Write the normalized model of the snapshot in `snapshot_dir` into
    `out_dir` (the `normalized/` folder itself). Returns the line count of
    each JSONL file."""
    snapshot_dir, out_dir = Path(snapshot_dir), Path(out_dir)
    manifest_path = snapshot_dir / snap.MANIFEST
    if not manifest_path.exists():
        raise snap.SnapshotError(f"{snapshot_dir.name}: no {snap.MANIFEST}")
    manifest_bytes = manifest_path.read_bytes()
    store = snap.Snapshot(snapshot_dir)
    norm = _Normalizer(store, load_config() if config is None else config)

    norm.load_trees()
    for repo, run_id, run_attempt, key in _attempts(store):
        norm.attempt(repo, run_id, run_attempt, key)
    norm.infer_between_jobs()
    changes = norm.changes()

    norm.runs.sort(key=lambda r: (r["repo"], r["run_id"], r["run_attempt"]))
    norm.jobs.sort(key=lambda j: (j["repo"], j["run_id"], j["run_attempt"], j["job_id"]))
    norm.results.sort(key=_result_order)
    norm.packages.sort(key=lambda p: (p["repo"], p["run_id"], p["run_attempt"], p["job_id"], p["log_line"]))

    out_dir.mkdir(parents=True, exist_ok=True)
    snap.write_jsonl(out_dir / "runs.jsonl", norm.runs)
    snap.write_jsonl(out_dir / "jobs.jsonl", norm.jobs)
    snap.write_jsonl(out_dir / "results.jsonl", norm.results)
    snap.write_jsonl(out_dir / "packages.jsonl", norm.packages)
    snap.write_jsonl(out_dir / "changes.jsonl", changes)
    snap.write_json(out_dir / "tree.json", norm.trees)
    snap.write_json(out_dir / "snapshot.json", {"manifest_sha256": snap.sha256_bytes(manifest_bytes)})
    return {
        "changes": len(changes),
        "jobs": len(norm.jobs),
        "packages": len(norm.packages),
        "results": len(norm.results),
        "runs": len(norm.runs),
    }
