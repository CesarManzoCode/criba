"""Reduced snapshot (CONTRACT §5.4).

`freeze` copies every object of a snapshot as is, except the logs and the
jobs lists: each log keeps only the lines the parsers and the change
detection read, byte for byte and in order; each jobs list loses the
`steps` of every job, which criba never reads. A reduced object's manifest
entry has `slim: true` and `source_sha256`, the SHA-256 of the stored full
object (the `sha256` of its entry in the source manifest). An object that is
already slim is copied.
"""

import json
import re
from pathlib import Path

from criba import snapshot as snap

_TIMESTAMP = re.compile(rb"^\S+Z ")

# Patterns are matched on the line without the BOM, timestamp and line end.
_KEEP = [
    re.compile(p)
    for p in (
        # go test -v
        rb"^\s*--- (?:PASS|FAIL|SKIP): ",
        rb"^ok ",
        rb"^FAIL",
        rb"^PASS",
        rb"^\?   ",
        rb"^panic:",
        # ExUnit and realtime's run_tests_with_retry.sh
        rb"^\s*Parameters:",
        rb"^\s*Finished in ",
        rb"\d+ tests?, \d+ failures?",
        rb"Running ExUnit",
        rb"There are no tests to run",
        rb"retrying only the failed tests",
        rb"Retry passed",
        rb"Retry also failed",
        rb"Retry selected no tests",
        # workflow
        rb"^##\[group\]Run ",
        rb"^##\[error\]",
        rb"^##\[warning\]",
        rb"^HEAD is now at ",
    )
]
# These lines are kept together with the given number of following lines.
_EXUNIT_FAILURE = re.compile(rb"^\s+\d+\) ")
_GIT_LOG = re.compile(rb"""^\[command\].*\bgit log -1 --format=['"]?%H['"]?\s*$""")
_FOLLOWING = ((_EXUNIT_FAILURE, 2), (_GIT_LOG, 1))


def _content(line: bytes) -> bytes:
    line = line.rstrip(b"\r\n")
    if line.startswith(b"\xef\xbb\xbf"):
        line = line[3:]
    return _TIMESTAMP.sub(b"", line, count=1)


def split_lines(text: bytes) -> list[bytes]:
    """Lines with their `\\n`; the last one may lack it. Only `\\n` splits."""
    lines = text.split(b"\n")
    out = [line + b"\n" for line in lines[:-1]]
    if lines[-1]:
        out.append(lines[-1])
    return out


def kept_line_numbers(text: bytes) -> list[int]:
    """0-based indexes of the lines `reduce_log` keeps, in order."""
    lines = split_lines(text)
    keep: set[int] = set()
    for i, line in enumerate(lines):
        content = _content(line)
        for pattern, following in _FOLLOWING:
            if pattern.search(content):
                keep.update(range(i, min(i + following + 1, len(lines))))
        if any(p.search(content) for p in _KEEP):
            keep.add(i)
    return sorted(keep)


def reduce_log(text: bytes) -> bytes:
    """The kept lines of a log, byte for byte and in order."""
    lines = split_lines(text)
    return b"".join(lines[i] for i in kept_line_numbers(text))


def reduce_jobs(data: bytes) -> bytes:
    """A stored jobs list without the `steps` of each job."""
    obj = json.loads(data)
    for job in obj.get("jobs") or []:
        job.pop("steps", None)
    return snap.dumps_json(obj).encode("utf-8")


def _reduce_log_object(data: bytes) -> bytes:
    return snap.compress_log(reduce_log(snap.decompress_log(data)))


# Manifest kind -> reduction of a stored object of that kind.
_REDUCERS = {"log": _reduce_log_object, "jobs": reduce_jobs}


def freeze(source: Path | str, out: Path | str) -> dict:
    """Write the reduced copy of snapshot `source` into `out`; returns the
    manifest written. `out` must not hold a snapshot already."""
    source, out = Path(source), Path(out)
    if not (source / snap.MANIFEST).exists():
        raise snap.SnapshotError(f"{source.name}: no {snap.MANIFEST}")
    if source.resolve() == out.resolve():
        raise snap.SnapshotError("--out must differ from --from")
    if (out / snap.MANIFEST).exists():
        raise snap.SnapshotError(f"{out.name} already holds a snapshot")
    src = snap.Snapshot(source)
    objects = {}
    for key in sorted(src.objects):
        entry = dict(src.objects[key])
        data = src.read_bytes(key)
        if entry["kind"] in _REDUCERS and not entry.get("slim"):
            data = _REDUCERS[entry["kind"]](data)
            entry["slim"] = True
            entry["source_sha256"] = entry["sha256"]
            entry["sha256"] = snap.sha256_bytes(data)
            entry["bytes"] = len(data)
        snap.write_atomic(out / entry["path"], data)
        objects[key] = entry
    manifest = {
        "format": snap.FORMAT,
        "last_download": dict(src.last_download),
        "objects": [objects[k] for k in sorted(objects)],
        "repos": [src.repos[n] for n in sorted(src.repos)],
    }
    snap.write_json(out / snap.MANIFEST, manifest)
    return manifest
