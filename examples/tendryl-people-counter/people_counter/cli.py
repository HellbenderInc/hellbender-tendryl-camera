"""Command-line interface: ``people-counter <command>``.

run        start counting (what the systemd service runs)
validate   check a config file and list every problem with its line
export     export history as CSV (FR-8)
status     print live counts from the running service
clear-history  delete all stored history (asks first)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from people_counter import __version__
from people_counter.config import ConfigError, load_config

DEFAULT_CONFIG = os.environ.get("PEOPLE_COUNTER_CONFIG", "config.yaml")


def _load(path: str):
    if not Path(path).exists():
        sys.exit(
            f"Config file not found: {path}\n"
            "Copy config.example.yaml to config.yaml, or pass --config PATH."
        )
    try:
        return load_config(path)
    except ConfigError as exc:
        sys.exit(f"Invalid config:\n{exc.format()}")


def _load_for_client(path: str):
    """Config for commands that talk to the running service.

    They only need the web port and database path, so a broken file (which the
    service is ignoring) should not stop them: fall back to the defaults.
    """
    from people_counter.config import Config

    try:
        return load_config(path, check_files=False)
    except ConfigError:
        print(
            f"Note: {path} has errors; using default settings to reach the service.",
            file=sys.stderr,
        )
        return Config()


def cmd_run(args: argparse.Namespace) -> int:
    from people_counter.app import App, with_overrides

    config = with_overrides(_load(args.config), source=args.source, uri=args.uri)
    App(
        config,
        print_counts=args.print,
        record_path=args.record,
        exit_at_end=args.exit_at_end,
    ).run()
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(exc.format(), file=sys.stderr)
        return 1
    print(
        f"{args.config} is valid: {len(config.regions)} region(s), "
        f"{len(config.tripwires)} tripwire(s), "
        f"modules: {', '.join(config.analytics) or 'none'}"
    )
    return 0


def _api_url(config, path: str) -> str:
    host = config.web.host if config.web.host not in ("0.0.0.0", "::") else "127.0.0.1"
    return f"http://{host}:{config.web.port}{path}"


def cmd_clear_history(args: argparse.Namespace) -> int:
    from people_counter.history import HistoryStore

    config = _load_for_client(args.config)
    what = "ALL stored history (counts, charts, today's totals and tripwire crossings)"
    if not args.yes:
        print(f"This permanently deletes {what}. It cannot be undone.")
        if input("Type 'yes' to continue: ").strip().lower() != "yes":
            print("Nothing deleted.")
            return 1
    request = urllib.request.Request(
        _api_url(config, "/api/history/clear"),
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as resp:
            result = json.load(resp)
        print(f"Deleted {result['deleted']} history rows via the running service.")
        return 0
    except urllib.error.HTTPError as exc:
        sys.exit(f"The service refused: {json.load(exc).get('error', exc)}")
    except (urllib.error.URLError, OSError):
        pass  # service not running: clear the database file directly
    store = HistoryStore(config.history.database)
    deleted = store.clear()
    store.close()
    print(f"Deleted {deleted} history rows from {config.history.database}.")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from people_counter.api import RANGES
    from people_counter.history import HistoryStore

    config = _load(args.config)
    store = HistoryStore(config.history.database)
    since = time.time() - RANGES[args.range] if args.range != "all" else 0
    out = open(args.output, "w", newline="") if args.output != "-" else sys.stdout  # noqa: SIM115
    try:
        n = store.export_csv(out, since)
    finally:
        if out is not sys.stdout:
            out.close()
        store.close()
    print(f"Exported {n} rows", file=sys.stderr)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    config = _load_for_client(args.config)
    try:
        with urllib.request.urlopen(_api_url(config, "/api/state"), timeout=5) as resp:
            state = json.load(resp)
    except (urllib.error.URLError, OSError) as exc:
        sys.exit(f"Service not reachable: {exc}")
    if args.json:
        print(json.dumps(state, indent=2))
        return 0
    series = state.get("series", {})
    print(f"fps {state.get('fps')}   people in view: {series.get('total', 0)}")
    for k, v in series.items():
        if k.startswith("region:"):
            print(f"  {k[7:]:<24} {v}")
    if "outside" in series:
        print(f"  {'(outside all regions)':<24} {series['outside']}")
    if state.get("tripwires"):
        print("tripwire crossings today:")
        for t in state["tripwires"]:
            print(f"  {t['name']:<24} in {t['in']:<6} out {t['out']}")
    if state.get("config_error"):
        print("\nConfig file has errors; still running the last valid config:")
        for p in state["config_error"]:
            print(f"  line {p['line']}: {p['message']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="people-counter", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name: str, func, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument(
            "-c",
            "--config",
            default=DEFAULT_CONFIG,
            help=f"config file (default: {DEFAULT_CONFIG})",
        )
        p.set_defaults(func=func)
        return p

    p = add("run", cmd_run, "start counting")
    p.add_argument("--print", action="store_true", help="print counts every second")
    p.add_argument("--record", metavar="FILE", help="also save detections to a JSONL recording")
    p.add_argument(
        "--source", choices=["camera", "rtsp", "file", "replay"], help="override camera.source"
    )
    p.add_argument("--uri", help="override camera.uri")
    p.add_argument(
        "--exit-at-end",
        action="store_true",
        help="exit when a file/recording ends (with camera.loop: false)",
    )

    add("validate", cmd_validate, "check a config file")

    p = add("export", cmd_export, "export history as CSV")
    p.add_argument("--range", choices=["1h", "24h", "7d", "all"], default="24h")
    p.add_argument("-o", "--output", default="-", help="file (default: stdout)")

    p = add("status", cmd_status, "show live counts from the running service")
    p.add_argument("--json", action="store_true")

    p = add("clear-history", cmd_clear_history, "delete all stored history")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    return args.func(args)
