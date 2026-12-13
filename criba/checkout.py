"""Tested commit of a job from what `actions/checkout` prints (CONTRACT §6).

- `tested_sha`: the full SHA on the line after `git log -1 --format=%H`.
- `head_sha` and `base_sha`: from `HEAD is now at <short> Merge <head> into
  <base>`, printed when a pull request checks out its test merge commit.

Lines may carry GitHub's timestamp prefix (`^\\S+Z `). The first match of
each line wins: later checkouts of other repositories do not override it.
"""

import re

_TIMESTAMP = re.compile(r"^\S+Z ")
_GIT_LOG = re.compile(r"""^\[command\].*\bgit log -1 --format=['"]?%H['"]?\s*$""")
_FULL_SHA = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})\s*$")
_MERGE = re.compile(r"^HEAD is now at [0-9a-f]+ Merge ([0-9a-f]{40}|[0-9a-f]{64}) into ([0-9a-f]{40}|[0-9a-f]{64})\s*$")


def strip_timestamp(line: str) -> str:
    """Line without the BOM and GitHub's `<ISO time>Z ` prefix."""
    return _TIMESTAMP.sub("", line.lstrip("﻿"), count=1)


def checkout_info(log: bytes | str) -> dict:
    """`{"tested_sha", "head_sha", "base_sha"}` found in a job log; each is
    None when its line is absent."""
    if isinstance(log, bytes):
        log = log.decode("utf-8", errors="replace")
    info = {"base_sha": None, "head_sha": None, "tested_sha": None}
    after_git_log = False
    for raw in log.splitlines():
        line = strip_timestamp(raw)
        if after_git_log:
            after_git_log = False
            m = _FULL_SHA.match(line)
            if m and info["tested_sha"] is None:
                info["tested_sha"] = m.group(1)
        if _GIT_LOG.match(line):
            after_git_log = True
            continue
        if info["head_sha"] is None:
            m = _MERGE.match(line)
            if m:
                info["head_sha"], info["base_sha"] = m.group(1), m.group(2)
        if info["tested_sha"] is not None and info["head_sha"] is not None:
            break
    return info


def tested_change(log: bytes | str | None, attempt_head_sha: str) -> dict:
    """`{"tested_sha", "head_sha", "base_sha"}` of a job (CONTRACT §6).

    Without the `git log` line (or without a log) the tested commit is the
    attempt's `head_sha` and there is no base. Without the merge line (a
    push) the head is the attempt's `head_sha` and there is no base.
    """
    info = checkout_info(log) if log is not None else {"base_sha": None, "head_sha": None, "tested_sha": None}
    if info["tested_sha"] is None:
        return {"base_sha": None, "head_sha": attempt_head_sha, "tested_sha": attempt_head_sha}
    if info["head_sha"] is None:
        return {"base_sha": None, "head_sha": attempt_head_sha, "tested_sha": info["tested_sha"]}
    return info
