"""Command line of criba (CONTRACT §3).

Exit codes: 0 success, 1 error, 2 wrong usage, 77 when `download` has no
token or no network.
"""

import argparse
import json
import lzma
import os
import sys
from pathlib import Path

from criba import snapshot as snap
from criba.config import ConfigError, load_config
from criba.cost import CostError, cost
from criba.detect import DetectError, detect
from criba.download import download, parse_time
from criba.freeze import freeze
from criba.github import Client, GitHubError, NetworkError
from criba.normalize import NormalizeError, normalize
from criba.parse_exunit import parse_exunit_log
from criba.parse_go import parse_go_log
from criba.render import render_flaky, render_replay
from criba.replay import ReplayError, replay
from criba.select import SelectError, select

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_UNAVAILABLE = 77


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="criba")
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    p = sub.add_parser("download", help="download runs, jobs and logs into a snapshot")
    p.add_argument("--since", required=True, help="start of the window (ISO 8601, inclusive)")
    p.add_argument("--until", required=True, help="end of the window (ISO 8601, exclusive)")
    p.add_argument("--out", required=True, help="snapshot directory")
    p.add_argument("--repo", action="append", metavar="OWNER/NAME", help="repository of criba.toml (repeatable)")

    p = sub.add_parser("freeze", help="write a reduced snapshot")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("parse-log", help="parse one test log into JSONL")
    p.add_argument("--lang", required=True, choices=("go", "exunit"))
    p.add_argument("--variant", required=True)
    p.add_argument("--partition", type=int)
    p.add_argument("file")

    p = sub.add_parser("normalize", help="build the normalized model")
    p.add_argument("--snapshot", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("detect", help="write flaky-report.json")
    p.add_argument("--normalized", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("select", help="write selections.jsonl")
    p.add_argument("--normalized", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("replay", help="write replay-report.json")
    p.add_argument("--normalized", required=True)
    p.add_argument("--flaky", required=True)
    p.add_argument("--selections", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("cost", help="write cost-report.json")
    p.add_argument("--normalized", required=True)
    p.add_argument("--flaky", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("run", help="run every step on a snapshot")
    p.add_argument("--snapshot", required=True)
    p.add_argument("--out", required=True)

    return parser


def _cmd_download(args, env, transport, stdout, stderr) -> int:
    try:
        since, until = parse_time(args.since), parse_time(args.until)
    except ValueError as e:
        print(f"criba: download: invalid time: {e}", file=stderr)
        return EXIT_USAGE
    if since >= until:
        print("criba: download: --since must be earlier than --until", file=stderr)
        return EXIT_USAGE
    try:
        config = load_config()
    except ConfigError as e:
        print(f"criba: {e}", file=stderr)
        return EXIT_ERROR
    names = args.repo or sorted(config)
    unknown = [n for n in names if n not in config]
    if unknown:
        print(f"criba: download: not in criba.toml: {', '.join(unknown)}", file=stderr)
        return EXIT_USAGE
    repos = [config[n] for n in dict.fromkeys(names)]

    token = env.get("GITHUB_TOKEN", "")
    if not token:
        print("criba: download: GITHUB_TOKEN is not set", file=stderr)
        return EXIT_UNAVAILABLE
    client = Client(token, transport=transport)
    try:
        client.check_access()
    except NetworkError as e:
        print(f"criba: download: no network: {e}", file=stderr)
        return EXIT_UNAVAILABLE
    except GitHubError as e:
        print(f"criba: download: {e}", file=stderr)
        return EXIT_ERROR

    try:
        snapshot = snap.Snapshot(args.out)
        last = download(client, snapshot, repos, since, until, err=stderr)
    except (GitHubError, snap.SnapshotError, OSError) as e:
        print(f"criba: download: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json(last))
    return EXIT_OK


def _cmd_freeze(args, stdout, stderr) -> int:
    try:
        manifest = freeze(args.source, args.out)
    except (snap.SnapshotError, OSError, lzma.LZMAError) as e:
        print(f"criba: freeze: {e}", file=stderr)
        return EXIT_ERROR
    slim = sum(1 for o in manifest["objects"] if o["slim"])
    stdout.write(snap.dumps_json({"objects": len(manifest["objects"]), "slim": slim}))
    return EXIT_OK


def _go_module() -> str:
    """`go_module` of the only Go repository of criba.toml."""
    config = load_config()
    modules = sorted({c.go_module for c in config.values() if c.language == "go"})
    if len(modules) != 1:
        raise ConfigError(f"criba.toml must have exactly one go_module, found {len(modules)}")
    return modules[0]


def read_log(path) -> bytes:
    """A log file as bytes; `.xz` files (by name or magic) are decompressed."""
    with open(path, "rb") as f:
        data = f.read()
    if str(path).endswith(".xz") or data.startswith(b"\xfd7zXZ\x00"):
        data = lzma.decompress(data)
    return data


def _cmd_parse_log(args, stdout, stderr) -> int:
    go_module = None
    if args.lang == "go":
        try:
            go_module = _go_module()
        except ConfigError as e:
            print(f"criba: {e}", file=stderr)
            return EXIT_ERROR
    try:
        text = read_log(args.file)
    except (OSError, lzma.LZMAError) as e:
        print(f"criba: parse-log: {args.file}: {e}", file=stderr)
        return EXIT_ERROR
    variant = args.variant.lower()
    if args.lang == "go":
        results = parse_go_log(text, variant, go_module, args.partition).results
    else:
        results = parse_exunit_log(text, variant, args.partition).results
    for record in results:
        stdout.write(snap.dumps_json(record))
    return EXIT_OK


def _cmd_normalize(args, stdout, stderr) -> int:
    try:
        counts = normalize(args.snapshot, Path(args.out) / "normalized")
    except ConfigError as e:
        print(f"criba: {e}", file=stderr)
        return EXIT_ERROR
    except (NormalizeError, snap.SnapshotError, OSError, ValueError, lzma.LZMAError) as e:
        print(f"criba: normalize: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json(counts))
    return EXIT_OK


def _cmd_detect(args, stdout, stderr) -> int:
    try:
        report = detect(args.normalized)
        snap.write_json(Path(args.out), report)
    except (DetectError, OSError, KeyError) as e:
        print(f"criba: detect: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json({"flaky": len(report["flaky"])}))
    return EXIT_OK


def _cmd_select(args, stdout, stderr) -> int:
    try:
        rows = select(args.normalized)
        snap.write_atomic(Path(args.out), "".join(snap.dumps_json(r) for r in rows).encode("utf-8"))
    except ConfigError as e:
        print(f"criba: {e}", file=stderr)
        return EXIT_ERROR
    except (SelectError, OSError, KeyError, TypeError, ValueError) as e:
        print(f"criba: select: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json({"changes": len(rows)}))
    return EXIT_OK


def _read_jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _cmd_replay(args, stdout, stderr) -> int:
    try:
        flaky = json.loads(Path(args.flaky).read_text(encoding="utf-8"))
        selections = _read_jsonl(Path(args.selections))
        report = replay(args.normalized, flaky, selections)
        snap.write_json(Path(args.out), report)
    except ConfigError as e:
        print(f"criba: {e}", file=stderr)
        return EXIT_ERROR
    except (ReplayError, OSError, KeyError, TypeError, AttributeError, ValueError) as e:
        print(f"criba: replay: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json(report["totals"]))
    return EXIT_OK


def _cmd_cost(args, stdout, stderr) -> int:
    try:
        flaky = json.loads(Path(args.flaky).read_text(encoding="utf-8"))
        report = cost(args.normalized, flaky)
        snap.write_json(Path(args.out), report)
    except (CostError, OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError) as e:
        print(f"criba: cost: {e}", file=stderr)
        return EXIT_ERROR
    stdout.write(snap.dumps_json(report["totals"]))
    return EXIT_OK


def _cmd_run(args, stdout, stderr) -> int:
    """normalize, detect, select, replay and cost in one process, then the
    Markdown reports, all into `--out` (CONTRACT §3)."""
    out = Path(args.out)
    model = out / "normalized"
    step = "normalize"
    try:
        normalize(args.snapshot, model)
        step = "detect"
        flaky = detect(model)
        snap.write_json(out / "flaky-report.json", flaky)
        step = "select"
        selections = select(model)
        snap.write_atomic(out / "selections.jsonl", "".join(snap.dumps_json(r) for r in selections).encode("utf-8"))
        step = "replay"
        replay_report = replay(model, flaky, selections)
        snap.write_json(out / "replay-report.json", replay_report)
        step = "cost"
        cost_report = cost(model, flaky)
        snap.write_json(out / "cost-report.json", cost_report)
        step = "render"
        snap.write_atomic(out / "flaky-report.md", render_flaky(flaky, cost_report).encode("utf-8"))
        snap.write_atomic(out / "replay-report.md", render_replay(replay_report).encode("utf-8"))
    except ConfigError as e:
        print(f"criba: {e}", file=stderr)
        return EXIT_ERROR
    except (
        NormalizeError,
        DetectError,
        SelectError,
        ReplayError,
        CostError,
        snap.SnapshotError,
        OSError,
        KeyError,
        TypeError,
        AttributeError,
        ValueError,
        lzma.LZMAError,
    ) as e:
        print(f"criba: run: {step}: {e}", file=stderr)
        return EXIT_ERROR
    summary = {"cost": cost_report["totals"], "flaky": len(flaky["flaky"]), "replay": replay_report["totals"]}
    stdout.write(snap.dumps_json(summary))
    return EXIT_OK


def main(argv=None, *, env=None, transport=None, stdout=None, stderr=None) -> int:
    """Entry point. `env` and `transport` are injectable for tests."""
    env = os.environ if env is None else env
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else EXIT_USAGE
    if args.command == "download":
        return _cmd_download(args, env, transport, stdout, stderr)
    if args.command == "freeze":
        return _cmd_freeze(args, stdout, stderr)
    if args.command == "parse-log":
        return _cmd_parse_log(args, stdout, stderr)
    if args.command == "normalize":
        return _cmd_normalize(args, stdout, stderr)
    if args.command == "detect":
        return _cmd_detect(args, stdout, stderr)
    if args.command == "select":
        return _cmd_select(args, stdout, stderr)
    if args.command == "replay":
        return _cmd_replay(args, stdout, stderr)
    if args.command == "cost":
        return _cmd_cost(args, stdout, stderr)
    if args.command == "run":
        return _cmd_run(args, stdout, stderr)
    print(f"criba: {args.command}: not implemented", file=stderr)
    return EXIT_USAGE
