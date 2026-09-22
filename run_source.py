from __future__ import annotations

import argparse
import subprocess
import sys

from specter.core import TerminalReporter
from specter.source_registry import get_source_config, source_keys

ROOT_DIR = get_source_config("kms").script_path.parents[2]
terminal = TerminalReporter("run_source", throttle_seconds=0.2)


def build_command(
    source: str,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    passthrough: list[str] | None = None,
) -> list[str]:
    config = get_source_config(source)
    command = [sys.executable, str(config.script_path)]

    if dry_run:
        if not config.supports_dry_run:
            raise ValueError(f"Source '{source}' does not support --dry-run")
        command.append("--dry-run")

    if limit is not None:
        if not config.supports_limit:
            raise ValueError(f"Source '{source}' does not support --limit")
        command.extend(["--limit", str(limit)])

    passthrough_args = list(passthrough or [])
    if passthrough_args and passthrough_args[0] == "--":
        passthrough_args = passthrough_args[1:]
    if config.default_passthrough and (not passthrough_args or passthrough_args[0].startswith("--")):
        passthrough_args = list(config.default_passthrough) + passthrough_args

    if passthrough_args:
        command.extend(passthrough_args)

    return command


def parse_args() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="Run a single Specter source scraper")
    parser.add_argument("--source", choices=source_keys(), required=True)
    parser.add_argument("--dry-run", action="store_true", help="Run source in dry-run mode if supported")
    parser.add_argument("--limit", type=int, default=None, help="Pass through source limit if supported")
    parser.add_argument(
        "--print-command",
        action="store_true",
        help="Print the resolved source command before running",
    )
    return parser.parse_known_args()


def main() -> int:
    args, passthrough = parse_args()
    try:
        command = build_command(
            args.source,
            dry_run=args.dry_run,
            limit=args.limit,
            passthrough=passthrough,
        )
    except ValueError as exc:
        terminal.error("gecersiz kaynak cagrisi", hata=str(exc))
        return 2

    if args.print_command:
        terminal.info("cozulmus komut", komut=" ".join(command))

    terminal.info("kaynak baslatiliyor", kaynak=args.source, dry_run=args.dry_run, limit=args.limit)
    completed = subprocess.run(command, cwd=ROOT_DIR)
    terminal.summary("kaynak tamamlandi", kaynak=args.source, returncode=int(completed.returncode))
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
