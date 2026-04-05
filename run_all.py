from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib import request

import run_source
from specter.monitoring import (
    DEFAULT_COVERAGE_DROP_THRESHOLD,
    DEFAULT_ERROR_RATE_THRESHOLD,
    dispatch_alerts,
    evaluate_results,
)


ROOT_DIR = Path(__file__).resolve().parent
GLOBAL_RUN_SUMMARY_FILE = ROOT_DIR / "data" / "raw" / "global_run_summary.json"
MONITORING_STATE_FILE = ROOT_DIR / "data" / "registry" / "monitoring_state.json"
ALERT_LOG_FILE = ROOT_DIR / "logs" / "monitoring" / "alerts.jsonl"
RAW_SUBDIRS = {
    "kms": "mevzuat",
    "aihm": "aihm_turkiye_kararlari",
    "aym_norm": "aym_norm_kararlar",
    "aym_siyasi_parti": "aym_siyasi_parti_kararlari",
    "detsis": "detsis_kaysis",
    "rekabet": "rekabet_kurumu_kararlari",
    "mevzuatgov": "mevzuatgov",
}


def source_output_dir(source: str) -> Path:
    return ROOT_DIR / "data" / "raw" / RAW_SUBDIRS[source]


def source_run_summary_path(source: str) -> Path:
    return source_output_dir(source) / "run_summary.json"


def load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def run_single_source(
    source: str,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    passthrough: list[str] | None = None,
    print_command: bool = False,
) -> dict[str, Any]:
    started_at = datetime.now()
    command = run_source.build_command(
        source,
        dry_run=dry_run,
        limit=limit,
        passthrough=passthrough or [],
    )
    if print_command:
        print(" ".join(command))

    completed = subprocess.run(
        command,
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
    )
    finished_at = datetime.now()
    run_summary_path = source_run_summary_path(source)
    source_summary = load_json_if_exists(run_summary_path)

    result = {
        "source": source,
        "command": command,
        "returncode": int(completed.returncode),
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "run_summary_path": str(run_summary_path),
        "run_summary_exists": run_summary_path.exists(),
        "source_run_summary": source_summary,
    }
    result["status"] = (
        source_summary.get("status")
        if source_summary and source_summary.get("status")
        else ("success" if completed.returncode == 0 else "failed")
    )
    return result


def build_global_summary(
    results: list[dict[str, Any]],
    *,
    started_at: datetime,
    finished_at: datetime,
    parallel: int = 1,
) -> dict[str, Any]:
    status_counts = {"success": 0, "partial": 0, "failed": 0}
    for result in results:
        status = result["status"]
        status_counts[status] = status_counts.get(status, 0) + 1

    return {
        "generated_at": finished_at.isoformat(),
        "run_started_at": started_at.isoformat(),
        "run_finished_at": finished_at.isoformat(),
        "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
        "parallelism": parallel,
        "sources_total": len(results),
        "status": "failed" if status_counts["failed"] else ("partial" if status_counts["partial"] else "success"),
        "status_counts": status_counts,
        "results": [
            {
                "source": result["source"],
                "status": result["status"],
                "returncode": result["returncode"],
                "duration_seconds": result["duration_seconds"],
                "run_summary_path": result["run_summary_path"],
                "run_summary_exists": result["run_summary_exists"],
            }
            for result in results
        ],
    }


def write_global_summary(payload: dict[str, Any], path: Path = GLOBAL_RUN_SUMMARY_FILE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def format_notification(payload: dict[str, Any]) -> str:
    counts = payload["status_counts"]
    return (
        f"run_all status={payload['status']} | "
        f"sources={payload['sources_total']} | "
        f"success={counts.get('success', 0)} partial={counts.get('partial', 0)} failed={counts.get('failed', 0)} | "
        f"duration={payload['duration_seconds']}s"
    )


def notify(payload: dict[str, Any], *, mode: str, target: str | None = None) -> None:
    message = format_notification(payload)
    if mode == "stdout":
        print(message)
        return
    if mode == "file":
        if not target:
            raise ValueError("--notify-target is required for file notifications")
        target_path = Path(target)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(message + "\n", encoding="utf-8")
        return
    if mode == "webhook":
        if not target:
            raise ValueError("--notify-target is required for webhook notifications")
        data = json.dumps({"message": message, "summary": payload}, ensure_ascii=False).encode("utf-8")
        req = request.Request(target, data=data, headers={"Content-Type": "application/json"}, method="POST")
        with request.urlopen(req, timeout=15):
            return
    raise ValueError(f"Unknown notify mode: {mode}")


def parse_args() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="Run all Specter sources")
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=sorted(run_source.SOURCE_SCRIPTS.keys()),
        default=sorted(run_source.SOURCE_SCRIPTS.keys()),
        help="Subset of sources to run",
    )
    parser.add_argument("--dry-run", action="store_true", help="Pass dry-run to sources that support it")
    parser.add_argument("--limit", type=int, default=None, help="Pass limit to sources that support it")
    parser.add_argument(
        "--parallel",
        type=int,
        default=1,
        help="Run sources in parallel with the given max worker count",
    )
    parser.add_argument(
        "--notify",
        choices=["stdout", "file", "webhook"],
        default=None,
        help="Send final run notification",
    )
    parser.add_argument("--notify-target", default=None, help="File path or webhook URL for notifications")
    parser.add_argument(
        "--alert",
        choices=["stdout", "file", "webhook"],
        default=None,
        help="Dispatch monitoring alerts if thresholds are exceeded",
    )
    parser.add_argument("--alert-target", default=None, help="File path or webhook URL for monitoring alerts")
    parser.add_argument(
        "--error-threshold",
        type=float,
        default=DEFAULT_ERROR_RATE_THRESHOLD,
        help="Alert when failed document ratio exceeds this threshold",
    )
    parser.add_argument(
        "--coverage-drop-threshold",
        type=float,
        default=DEFAULT_COVERAGE_DROP_THRESHOLD,
        help="Alert when coverage ratio drops more than this amount versus previous run",
    )
    parser.add_argument("--print-commands", action="store_true", help="Print resolved commands before running")
    return parser.parse_known_args()


def main() -> int:
    args, passthrough = parse_args()
    started_at = datetime.now()

    results: list[dict[str, Any]] = []
    if args.parallel <= 1:
        for source in args.sources:
            results.append(
                run_single_source(
                    source,
                    dry_run=args.dry_run,
                    limit=args.limit,
                    passthrough=passthrough,
                    print_command=args.print_commands,
                )
            )
    else:
        with ThreadPoolExecutor(max_workers=args.parallel) as pool:
            futures = {
                pool.submit(
                    run_single_source,
                    source,
                    dry_run=args.dry_run,
                    limit=args.limit,
                    passthrough=passthrough,
                    print_command=args.print_commands,
                ): source
                for source in args.sources
            }
            for future in as_completed(futures):
                results.append(future.result())
        results.sort(key=lambda item: args.sources.index(item["source"]))

    finished_at = datetime.now()
    summary = build_global_summary(results, started_at=started_at, finished_at=finished_at, parallel=args.parallel)
    monitoring = evaluate_results(
        results,
        state_path=MONITORING_STATE_FILE,
        alert_log_path=ALERT_LOG_FILE,
        error_rate_threshold=args.error_threshold,
        coverage_drop_threshold=args.coverage_drop_threshold,
    )
    summary["monitoring"] = {
        "alerts_count": len(monitoring["alerts"]),
        "state_file": str(MONITORING_STATE_FILE),
        "alert_log_file": str(ALERT_LOG_FILE),
        "sources": monitoring["sources"],
    }
    write_global_summary(summary)

    if args.notify:
        notify(summary, mode=args.notify, target=args.notify_target)
    if args.alert and monitoring["alerts"]:
        dispatch_alerts(monitoring["alerts"], mode=args.alert, target=args.alert_target)

    if any(result["returncode"] != 0 for result in results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
