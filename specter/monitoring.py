from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib import request

from specter.core import TerminalReporter


DEFAULT_ERROR_RATE_THRESHOLD = 0.05
DEFAULT_COVERAGE_DROP_THRESHOLD = 0.05
DEFAULT_WEBHOOK_RETRIES = 3
DEFAULT_WEBHOOK_BACKOFF_SECONDS = 0.5
terminal = TerminalReporter("monitoring", throttle_seconds=0.2)


def load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not Path(path).exists():
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def count_jsonl_records(path: Path) -> int:
    file_path = Path(path)
    if not file_path.exists():
        return 0
    return sum(1 for line in file_path.read_text(encoding="utf-8").splitlines() if line.strip())


def compute_error_rate(run_summary: dict[str, Any], *, error_events: int = 0) -> float:
    documents = run_summary.get("documents", {})
    failed = int(documents.get("failed", 0))
    downloaded_ok = int(documents.get("downloaded_ok", 0))
    skipped = int(documents.get("skipped", 0))
    duplicates = int(documents.get("duplicates", 0))
    processed_total = downloaded_ok + skipped + duplicates + failed
    if processed_total <= 0:
        return 1.0 if failed or error_events else 0.0
    return max(failed, error_events) / processed_total


def compute_coverage_ratio(coverage_report: dict[str, Any]) -> float | None:
    summary = coverage_report.get("summary", {})
    expected_total = int(summary.get("expected_total", 0))
    parsed_total = int(summary.get("parsed_total", 0))
    if expected_total <= 0:
        return None
    return parsed_total / expected_total


def load_monitoring_state(path: Path) -> dict[str, Any]:
    return load_json_if_exists(path) or {"sources": {}}


def save_monitoring_state(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def append_alert_log(path: Path, alerts: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not alerts:
        return path
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        for alert in alerts:
            fh.write(json.dumps(alert, ensure_ascii=False) + "\n")
    return path


def format_alerts(alerts: list[dict[str, Any]]) -> str:
    if not alerts:
        return "monitoring: no alerts"
    return "\n".join(
        f"[{alert['level'].upper()}] {alert['source']} {alert['code']}: {alert['message']}"
        for alert in alerts
    )


def post_webhook_with_retry(
    target: str,
    payload: dict[str, Any],
    *,
    timeout: int = 15,
    max_retries: int = DEFAULT_WEBHOOK_RETRIES,
    backoff_seconds: float = DEFAULT_WEBHOOK_BACKOFF_SECONDS,
) -> None:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last_error: Exception | None = None
    for attempt in range(max_retries):
        try:
            req = request.Request(target, data=data, headers={"Content-Type": "application/json"}, method="POST")
            with request.urlopen(req, timeout=timeout):
                return
        except Exception as exc:
            last_error = exc
            if attempt == max_retries - 1:
                break
            time.sleep(backoff_seconds * (attempt + 1))
    if last_error is not None:
        raise last_error


def dispatch_alerts(alerts: list[dict[str, Any]], *, mode: str, target: str | None = None) -> None:
    message = format_alerts(alerts)
    if mode == "stdout":
        terminal.warn("uyarilar gonderiliyor", adet=len(alerts))
        terminal.info(message)
        return
    if mode == "file":
        if not target:
            raise ValueError("--alert-target is required for file alerts")
        target_path = Path(target)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(message + "\n", encoding="utf-8")
        return
    if mode == "webhook":
        if not target:
            raise ValueError("--alert-target is required for webhook alerts")
        post_webhook_with_retry(target, {"message": message, "alerts": alerts})
        return
    raise ValueError(f"Unknown alert mode: {mode}")


def evaluate_results(
    results: list[dict[str, Any]],
    *,
    state_path: Path,
    alert_log_path: Path,
    error_rate_threshold: float = DEFAULT_ERROR_RATE_THRESHOLD,
    coverage_drop_threshold: float = DEFAULT_COVERAGE_DROP_THRESHOLD,
) -> dict[str, Any]:
    state = load_monitoring_state(state_path)
    previous_sources = state.get("sources", {})
    alerts: list[dict[str, Any]] = []
    next_sources: dict[str, Any] = dict(previous_sources)
    evaluated_sources: list[dict[str, Any]] = []
    generated_at = datetime.now().isoformat()
    first_run_sources: list[str] = []

    for result in results:
        source = result["source"]
        run_summary = result.get("source_run_summary") or {}
        run_summary_path = Path(result["run_summary_path"])
        output_dir = run_summary_path.parent
        coverage_report = load_json_if_exists(output_dir / "coverage_report.json") or {}
        errors_count = count_jsonl_records(output_dir / "errors.jsonl")
        error_rate = compute_error_rate(run_summary, error_events=errors_count)
        coverage_ratio = compute_coverage_ratio(coverage_report)
        previous_entry = previous_sources.get(source, {})
        previous_coverage_ratio = previous_entry.get("coverage_ratio")
        baseline_initialized = previous_coverage_ratio is not None
        if not baseline_initialized:
            first_run_sources.append(source)

        source_alerts: list[dict[str, Any]] = []
        if error_rate > error_rate_threshold:
            source_alerts.append(
                {
                    "timestamp": generated_at,
                    "source": source,
                    "level": "error",
                    "code": "error_rate_exceeded",
                    "message": (
                        f"error rate {error_rate:.3f} exceeded threshold {error_rate_threshold:.3f}"
                    ),
                    "context": {
                        "error_rate": error_rate,
                        "threshold": error_rate_threshold,
                        "errors_count": errors_count,
                        "run_summary_path": str(run_summary_path),
                    },
                }
            )

        if (
            coverage_ratio is not None
            and previous_coverage_ratio is not None
            and (previous_coverage_ratio - coverage_ratio) > coverage_drop_threshold
        ):
            source_alerts.append(
                {
                    "timestamp": generated_at,
                    "source": source,
                    "level": "warning",
                    "code": "coverage_drop_detected",
                    "message": (
                        f"coverage ratio dropped from {previous_coverage_ratio:.3f} to {coverage_ratio:.3f}"
                    ),
                    "context": {
                        "current_coverage_ratio": coverage_ratio,
                        "previous_coverage_ratio": previous_coverage_ratio,
                        "drop": previous_coverage_ratio - coverage_ratio,
                        "threshold": coverage_drop_threshold,
                    },
                }
            )

        alerts.extend(source_alerts)
        evaluated_sources.append(
            {
                "source": source,
                "status": result["status"],
                "error_rate": error_rate,
                "errors_count": errors_count,
                "coverage_ratio": coverage_ratio,
                "previous_coverage_ratio": previous_coverage_ratio,
                "baseline_initialized": baseline_initialized,
                "alerts_count": len(source_alerts),
            }
        )
        next_sources[source] = {
            "updated_at": generated_at,
            "status": result["status"],
            "error_rate": error_rate,
            "errors_count": errors_count,
            "coverage_ratio": coverage_ratio,
            "run_summary_path": str(run_summary_path),
        }

    payload = {
        "generated_at": generated_at,
        "error_rate_threshold": error_rate_threshold,
        "coverage_drop_threshold": coverage_drop_threshold,
        "first_run_sources": first_run_sources,
        "notes": {
            "coverage_drop": (
                "coverage drop alerti yalnizca onceki run baseline'i varsa degerlendirilir"
            ),
            "suggested_initial_thresholds": {
                "error_rate_threshold": DEFAULT_ERROR_RATE_THRESHOLD,
                "coverage_drop_threshold": DEFAULT_COVERAGE_DROP_THRESHOLD,
            },
        },
        "alerts": alerts,
        "sources": evaluated_sources,
    }

    save_monitoring_state(state_path, {"generated_at": generated_at, "sources": next_sources})
    append_alert_log(alert_log_path, alerts)
    return payload
