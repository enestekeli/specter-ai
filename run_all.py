from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import run_source
from specter.monitoring import (
    DEFAULT_COVERAGE_DROP_THRESHOLD,
    DEFAULT_ERROR_RATE_THRESHOLD,
    dispatch_alerts,
    evaluate_results,
    post_webhook_with_retry,
)
from specter.core import TerminalReporter
from specter.source_registry import get_source_config, source_keys
from specter.source_registry import readiness_levels, source_keys_by_readiness


ROOT_DIR = Path(__file__).resolve().parent
GLOBAL_RUN_SUMMARY_FILE = ROOT_DIR / "data" / "raw" / "global_run_summary.json"
MONITORING_STATE_FILE = ROOT_DIR / "data" / "registry" / "monitoring_state.json"
ALERT_LOG_FILE = ROOT_DIR / "logs" / "monitoring" / "alerts.jsonl"
RUN_ALL_LOG_DIR = ROOT_DIR / "logs" / "run_all"
terminal = TerminalReporter("run_all", throttle_seconds=0.25)


def source_output_dir(source: str) -> Path:
    return ROOT_DIR / "data" / "raw" / get_source_config(source).output_subdir


def source_run_summary_path(source: str) -> Path:
    return source_output_dir(source) / "run_summary.json"


def load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def source_process_log_paths(source: str, *, started_at: datetime, attempt: int = 1) -> tuple[Path, Path]:
    stamp = started_at.strftime("%Y%m%d_%H%M%S")
    base_dir = RUN_ALL_LOG_DIR / source
    base_dir.mkdir(parents=True, exist_ok=True)
    return (
        base_dir / f"{stamp}_attempt{attempt}_stdout.log",
        base_dir / f"{stamp}_attempt{attempt}_stderr.log",
    )


def _tee_process(
    command: list[str],
    *,
    cwd: Path,
    stdout_path: Path,
    stderr_path: Path,
    timeout_seconds: int,
    live: bool = True,
    prefix: str = "",
) -> tuple[int, bool]:
    """Subprocess'i çalıştır; her satırı hem log dosyasına hem terminale yaz.

    Returns: (returncode, timed_out)
    """
    import threading

    proc = subprocess.Popen(
        command,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)

    def drain(pipe, log_path: Path, terminal: bool):
        with log_path.open("w", encoding="utf-8", newline="\n") as fh:
            for line in pipe:
                fh.write(line)
                fh.flush()
                if terminal and live:
                    _safe_terminal_write(f"{prefix}{line}")

    t_out = threading.Thread(target=drain, args=(proc.stdout, stdout_path, True), daemon=True)
    t_err = threading.Thread(target=drain, args=(proc.stderr, stderr_path, True), daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        proc.kill()
        timed_out = True
    finally:
        t_out.join()
        t_err.join()

    if timed_out:
        with stderr_path.open("a", encoding="utf-8") as fh:
            fh.write(f"\nTimed out after {timeout_seconds}s\n")

    return proc.returncode if not timed_out else 124, timed_out


def _safe_terminal_write(value: str) -> None:
    try:
        sys.stdout.write(value)
    except UnicodeEncodeError:
        encoded = value.encode(sys.stdout.encoding or "utf-8", errors="replace")
        sys.stdout.buffer.write(encoded)
    sys.stdout.flush()


def run_single_source(
    source: str,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    passthrough: list[str] | None = None,
    print_command: bool = False,
    attempt: int = 1,
    quiet: bool = False,
) -> dict[str, Any]:
    started_at = datetime.now()
    command = run_source.build_command(
        source,
        dry_run=dry_run,
        limit=limit,
        passthrough=passthrough or [],
    )
    source_config = get_source_config(source)
    if print_command:
        print(" ".join(command))

    stdout_path, stderr_path = source_process_log_paths(source, started_at=started_at, attempt=attempt)
    prefix = f"[{source}] " if not quiet else ""
    returncode, timed_out = _tee_process(
        command,
        cwd=ROOT_DIR,
        stdout_path=stdout_path,
        stderr_path=stderr_path,
        timeout_seconds=source_config.timeout_seconds,
        live=not quiet,
        prefix=prefix,
    )
    completed = type("Completed", (), {"returncode": returncode})()
    finished_at = datetime.now()
    run_summary_path = source_run_summary_path(source)
    source_summary = load_json_if_exists(run_summary_path)

    result = {
        "source": source,
        "command": command,
        "returncode": int(completed.returncode),
        "attempt": attempt,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
        "stdout_path": str(stdout_path),
        "stderr_path": str(stderr_path),
        "run_summary_path": str(run_summary_path),
        "run_summary_exists": run_summary_path.exists(),
        "source_run_summary": source_summary,
        "timeout_seconds": source_config.timeout_seconds,
        "timed_out": timed_out,
    }
    if timed_out:
        result["status"] = "failed"
        result["status_origin"] = "subprocess_timeout"
    elif source_summary and source_summary.get("status"):
        result["status"] = source_summary["status"]
        result["status_origin"] = "run_summary"
    else:
        result["status"] = "success" if completed.returncode == 0 else "failed"
        result["status_origin"] = "returncode_fallback"
    return result


def retry_failed_results(
    results: list[dict[str, Any]],
    *,
    retries: int,
    retry_backoff_seconds: float,
    dry_run: bool,
    limit: int | None,
    passthrough: list[str],
    print_command: bool,
    quiet: bool = False,
) -> list[dict[str, Any]]:
    updated_results = list(results)
    index_by_source = {result["source"]: idx for idx, result in enumerate(updated_results)}
    for source in [result["source"] for result in updated_results if result["status"] == "failed"]:
        latest = updated_results[index_by_source[source]]
        for attempt in range(2, retries + 2):
            terminal.warn(
                "kaynak yeniden deneniyor",
                kaynak=source,
                deneme=attempt,
                onceki_durum=latest.get("status"),
                bekleme_saniye=retry_backoff_seconds * (attempt - 1),
            )
            time.sleep(retry_backoff_seconds * (attempt - 1))
            latest = run_single_source(
                source,
                dry_run=dry_run,
                limit=limit,
                passthrough=passthrough,
                print_command=print_command,
                attempt=attempt,
                quiet=quiet,
            )
            updated_results[index_by_source[source]] = latest
            terminal.info(
                "yeniden deneme tamamlandi",
                kaynak=source,
                deneme=attempt,
                durum=latest["status"],
                durum_kaynagi=latest.get("status_origin"),
                sure_saniye=latest.get("duration_seconds"),
            )
            if latest["status"] != "failed":
                break
    return updated_results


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
                "status_origin": result.get("status_origin", "unknown"),
                "attempt": result.get("attempt", 1),
                "duration_seconds": result["duration_seconds"],
                "run_summary_path": result["run_summary_path"],
                "run_summary_exists": result["run_summary_exists"],
                "timed_out": result.get("timed_out", False),
                "stdout_path": result.get("stdout_path"),
                "stderr_path": result.get("stderr_path"),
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
        post_webhook_with_retry(target, {"message": message, "summary": payload})
        return
    raise ValueError(f"Unknown notify mode: {mode}")


def parse_args() -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description="Run all Specter sources")
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=source_keys(),
        default=None,
        help="Subset of sources to run",
    )
    parser.add_argument(
        "--source-status",
        nargs="+",
        choices=readiness_levels(),
        default=None,
        help="Select sources by readiness status, e.g. implemented or validated",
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
    parser.add_argument("--quiet", action="store_true", help="Scraper çıktısını terminale basma, sadece log dosyasına yaz")
    parser.add_argument(
        "--retry-failed",
        type=int,
        default=0,
        help="Retry failed sources this many times",
    )
    parser.add_argument(
        "--retry-backoff-seconds",
        type=float,
        default=2.0,
        help="Base backoff between failed-source retries",
    )
    return parser.parse_known_args()


def resolve_requested_sources(sources: list[str] | None, source_statuses: list[str] | None) -> list[str]:
    selected: set[str] = set(sources or [])
    for status in source_statuses or []:
        selected.update(source_keys_by_readiness(status))
    return sorted(selected) if selected else source_keys()


def main() -> int:
    args, passthrough = parse_args()
    args.sources = resolve_requested_sources(getattr(args, "sources", None), getattr(args, "source_status", None))
    started_at = datetime.now()
    terminal.info(
        "toplu calistirma basladi",
        kaynaklar=",".join(args.sources),
        parallel=args.parallel,
        dry_run=args.dry_run,
        limit=args.limit,
    )

    # Paralel modda birden fazla kaynak aynı anda terminale yazarsa karışır — quiet zorla
    quiet = args.quiet or args.parallel > 1

    results: list[dict[str, Any]] = []
    if args.parallel <= 1:
        for index, source in enumerate(args.sources, start=1):
            terminal.info("kaynak calisiyor", kaynak=source, sira=index, toplam=len(args.sources))
            result = run_single_source(
                source,
                dry_run=args.dry_run,
                limit=args.limit,
                passthrough=passthrough,
                print_command=args.print_commands,
                quiet=quiet,
            )
            results.append(result)
            terminal.progress(
                "sources",
                current=index,
                total=len(args.sources),
                force=True,
                kaynak=source,
                durum=result["status"],
                durum_kaynagi=result.get("status_origin"),
                sure_saniye=result["duration_seconds"],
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
                    attempt=1,
                    quiet=True,  # paralel modda her zaman sessiz
                ): source
                for source in args.sources
            }
            completed_count = 0
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                completed_count += 1
                terminal.progress(
                    "sources",
                    current=completed_count,
                    total=len(args.sources),
                    force=True,
                    kaynak=result["source"],
                    durum=result["status"],
                    durum_kaynagi=result.get("status_origin"),
                    sure_saniye=result["duration_seconds"],
                )
        results.sort(key=lambda item: args.sources.index(item["source"]))

    if args.retry_failed > 0 and any(result["status"] == "failed" for result in results):
        results = retry_failed_results(
            results,
            retries=args.retry_failed,
            retry_backoff_seconds=args.retry_backoff_seconds,
            dry_run=args.dry_run,
            limit=args.limit,
            passthrough=passthrough,
            print_command=args.print_commands,
        )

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

    terminal.summary(
        "toplu calistirma tamamlandi",
        durum=summary["status"],
        basarili=summary["status_counts"].get("success", 0),
        kismi=summary["status_counts"].get("partial", 0),
        basarisiz=summary["status_counts"].get("failed", 0),
        uyari=len(monitoring["alerts"]),
        sure_saniye=summary["duration_seconds"],
    )

    if any(result["status"] == "failed" for result in results):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
