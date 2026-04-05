from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent

SOURCE_SCRIPTS = {
    "kms": ROOT_DIR / "sources" / "kms" / "mevzuat_downloader.py",
    "aihm": ROOT_DIR / "sources" / "aihm" / "aihm_downloader.py",
    "aym_norm": ROOT_DIR / "sources" / "aym" / "aym_norm_downloader.py",
    "aym_siyasi_parti": ROOT_DIR / "sources" / "aym" / "aym_siyasi_parti_downloader.py",
    "detsis": ROOT_DIR / "sources" / "detsis" / "detsis_kaysis_pipeline.py",
    "rekabet": ROOT_DIR / "sources" / "rekabet" / "rekabet_kararlari_downloader.py",
    "mevzuatgov": ROOT_DIR / "sources" / "mevzuatgov" / "mevzuatgov.py",
}

SOURCE_SUPPORT = {
    "kms": {"dry_run": True, "limit": True},
    "aihm": {"dry_run": False, "limit": True},
    "aym_norm": {"dry_run": False, "limit": True},
    "aym_siyasi_parti": {"dry_run": False, "limit": True},
    "detsis": {"dry_run": False, "limit": False},
    "rekabet": {"dry_run": True, "limit": True},
    "mevzuatgov": {"dry_run": True, "limit": False},
}


def build_command(
    source: str,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    passthrough: list[str] | None = None,
) -> list[str]:
    if source not in SOURCE_SCRIPTS:
        raise ValueError(f"Unknown source: {source}")

    support = SOURCE_SUPPORT[source]
    command = [sys.executable, str(SOURCE_SCRIPTS[source])]

    if dry_run:
        if not support["dry_run"]:
            raise ValueError(f"Source '{source}' does not support --dry-run")
        command.append("--dry-run")

    if limit is not None:
        if not support["limit"]:
            raise ValueError(f"Source '{source}' does not support --limit")
        command.extend(["--limit", str(limit)])

    passthrough_args = list(passthrough or [])
    if source == "detsis" and (not passthrough_args or passthrough_args[0].startswith("--")):
        passthrough_args.insert(0, "run-all")

    if passthrough_args:
        command.extend(passthrough_args)

    return command


def parse_args() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="Run a single Specter source scraper")
    parser.add_argument("--source", choices=sorted(SOURCE_SCRIPTS.keys()), required=True)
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
        print(str(exc), file=sys.stderr)
        return 2

    if args.print_command:
        print(" ".join(command))

    completed = subprocess.run(command, cwd=ROOT_DIR)
    return int(completed.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
