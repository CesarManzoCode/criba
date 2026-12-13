"""Snapshot store in the `criba-snapshot/1` format (CONTRACT §5.2).

Objects are immutable files under `DIR/objects/`; `DIR/manifest.json` lists
each one with its SHA-256 and size. Every JSON written by criba goes through
`dumps_json` so the bytes are deterministic (CONTRACT §3).
"""

import hashlib
import json
import lzma
import os
from pathlib import Path

FORMAT = "criba-snapshot/1"
MANIFEST = "manifest.json"
OBJECTS = "objects"

# Folder under objects/<owner>__<name>/ -> manifest kind.
KINDS = {"runs": "run", "jobs": "jobs", "logs": "log", "changes": "changes", "tree": "tree"}


class SnapshotError(Exception):
    pass


def dumps_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")) + "\n"


def write_atomic(path: Path, data: bytes) -> None:
    """Write `data` to `path` through a temporary file and a rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def write_json(path: Path, obj) -> None:
    write_atomic(Path(path), dumps_json(obj).encode("utf-8"))


def write_jsonl(path: Path, rows) -> None:
    """Like `write_atomic` for one `dumps_json` line per row, written as it
    goes: the normalized results do not fit in memory a second time."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            for row in rows:
                f.write(dumps_json(row))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def interner():
    """A function that returns one shared object per equal string or int.
    The normalized model repeats the same repo, commit, unit, name and
    field names on hundreds of thousands of rows; sharing them keeps every
    step under the 1 GiB of CONTRACT §1."""
    cache: dict = {}

    def intern(value):
        if type(value) is str or type(value) is int:
            return cache.setdefault(value, value)
        return value

    return intern


def intern_row(row: dict, intern) -> dict:
    return {intern(k): intern(v) for k, v in row.items()}


def read_jsonl(path: Path) -> list[dict]:
    """Rows of a JSONL file, with strings and ints shared (`interner`)."""
    intern = interner()
    with open(path, encoding="utf-8") as f:
        return [intern_row(json.loads(line), intern) for line in f if line.strip()]


def compress_log(text: bytes) -> bytes:
    return lzma.compress(text, format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=6)


def decompress_log(data: bytes) -> bytes:
    return lzma.decompress(data)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def object_key(slug: str, folder: str, name: str) -> str:
    """Relative path of an object, e.g. `objects/supabase__auth/runs/1-1.json`."""
    if folder not in KINDS:
        raise SnapshotError(f"unknown object folder {folder!r}")
    return f"{OBJECTS}/{slug}/{folder}/{name}"


def run_key(slug: str, run_id: int, attempt: int) -> str:
    return object_key(slug, "runs", f"{run_id}-{attempt}.json")


def jobs_key(slug: str, run_id: int, attempt: int) -> str:
    return object_key(slug, "jobs", f"{run_id}-{attempt}.json")


def log_key(slug: str, job_id: int) -> str:
    return object_key(slug, "logs", f"{job_id}.log.xz")


def changes_key(slug: str, tested_sha: str) -> str:
    return object_key(slug, "changes", f"{tested_sha}.json")


def tree_key(slug: str, ref_sha: str) -> str:
    return object_key(slug, "tree", f"{ref_sha}.json")


def _kind_of(key: str) -> str:
    parts = key.split("/")
    if len(parts) != 4 or parts[0] != OBJECTS or parts[2] not in KINDS:
        raise SnapshotError(f"invalid object key {key!r}")
    return KINDS[parts[2]]


class Snapshot:
    """A snapshot directory. Created empty if it has no manifest yet.

    `new` and `present` count the objects written and the objects found
    already stored during this session; `save()` records them in
    `last_download`.
    """

    def __init__(self, root: Path | str):
        self.root = Path(root)
        self.repos: dict[str, dict] = {}
        self.objects: dict[str, dict] = {}
        self.last_download = {"new": 0, "present": 0}
        self.new = 0
        self.present = 0
        path = self.root / MANIFEST
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                raise SnapshotError(f"cannot read {MANIFEST}: {e}") from e
            if data.get("format") != FORMAT:
                raise SnapshotError(f"{MANIFEST}: format is not {FORMAT}")
            self.repos = {r["name"]: r for r in data.get("repos", [])}
            self.objects = {o["key"]: o for o in data.get("objects", [])}
            self.last_download = data.get("last_download", self.last_download)

    # -- objects ---------------------------------------------------------

    def has(self, key: str) -> bool:
        return key in self.objects

    def mark_present(self, key: str) -> None:
        if key not in self.objects:
            raise SnapshotError(f"{key} is not in the manifest")
        self.present += 1

    def _put(self, key: str, repo: str, source: str, data: bytes) -> None:
        if key in self.objects:
            raise SnapshotError(f"{key} already stored; objects are immutable")
        kind = _kind_of(key)
        write_atomic(self.root / key, data)
        self.objects[key] = {
            "bytes": len(data),
            "key": key,
            "kind": kind,
            "path": key,
            "repo": repo,
            "sha256": sha256_bytes(data),
            "slim": False,
            "source": source,
        }
        self.new += 1

    def put_json(self, key: str, repo: str, source: str, obj) -> None:
        self._put(key, repo, source, dumps_json(obj).encode("utf-8"))

    def put_log(self, key: str, repo: str, source: str, text: bytes) -> None:
        if not key.endswith(".log.xz"):
            raise SnapshotError(f"log key must end in .log.xz: {key}")
        self._put(key, repo, source, compress_log(text))

    def read_bytes(self, key: str, verify: bool = True) -> bytes:
        entry = self.objects.get(key)
        if entry is None:
            raise SnapshotError(f"{key} is not in the manifest")
        try:
            data = (self.root / entry["path"]).read_bytes()
        except OSError as e:
            raise SnapshotError(f"cannot read {key}: {e.strerror}") from e
        if verify and sha256_bytes(data) != entry["sha256"]:
            raise SnapshotError(f"{key}: SHA-256 does not match the manifest")
        return data

    def read_json(self, key: str):
        return json.loads(self.read_bytes(key).decode("utf-8"))

    def read_log(self, key: str) -> bytes:
        return decompress_log(self.read_bytes(key))

    # -- repositories and manifest ---------------------------------------

    def set_repo(self, name: str, since: str, until: str, ref_sha: str | None = None) -> None:
        self.repos[name] = {"name": name, "ref_sha": ref_sha, "since": since, "until": until}

    def manifest(self) -> dict:
        return {
            "format": FORMAT,
            "last_download": dict(self.last_download),
            "objects": [self.objects[k] for k in sorted(self.objects)],
            "repos": [self.repos[n] for n in sorted(self.repos)],
        }

    def save(self, finished_download: bool = False) -> None:
        """Write the manifest. With `finished_download`, record this
        session's `new` and `present` counts as `last_download`."""
        if finished_download:
            self.last_download = {"new": self.new, "present": self.present}
        write_json(self.root / MANIFEST, self.manifest())
