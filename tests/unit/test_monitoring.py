from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from specter import monitoring


def test_compute_error_rate_uses_failed_documents():
    rate = monitoring.compute_error_rate(
        {
            "documents": {
                "downloaded_ok": 90,
                "skipped": 5,
                "duplicates": 0,
                "failed": 5,
            }
        }
    )

    assert rate == 0.05


def test_compute_coverage_ratio_reads_summary():
    ratio = monitoring.compute_coverage_ratio({"summary": {"expected_total": 200, "parsed_total": 150}})

    assert ratio == 0.75


def test_evaluate_results_emits_error_rate_alert(tmp_path: Path):
    source_dir = tmp_path / "data" / "raw" / "kms"
    source_dir.mkdir(parents=True)
    (source_dir / "coverage_report.json").write_text(
        json.dumps({"summary": {"expected_total": 100, "parsed_total": 100}}),
        encoding="utf-8",
    )
    (source_dir / "errors.jsonl").write_text("", encoding="utf-8")

    payload = monitoring.evaluate_results(
        [
            {
                "source": "kms",
                "status": "partial",
                "run_summary_path": str(source_dir / "run_summary.json"),
                "source_run_summary": {
                    "documents": {
                        "downloaded_ok": 90,
                        "skipped": 0,
                        "duplicates": 0,
                        "failed": 10,
                    }
                },
            }
        ],
        state_path=tmp_path / "monitoring_state.json",
        alert_log_path=tmp_path / "alerts.jsonl",
        error_rate_threshold=0.05,
        coverage_drop_threshold=0.05,
    )

    assert len(payload["alerts"]) == 1
    assert payload["alerts"][0]["code"] == "error_rate_exceeded"


def test_evaluate_results_detects_coverage_drop_against_previous_state(tmp_path: Path):
    state_path = tmp_path / "monitoring_state.json"
    state_path.write_text(
        json.dumps(
            {
                "sources": {
                    "aihm": {
                        "coverage_ratio": 0.95,
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    source_dir = tmp_path / "data" / "raw" / "aihm"
    source_dir.mkdir(parents=True)
    (source_dir / "coverage_report.json").write_text(
        json.dumps({"summary": {"expected_total": 100, "parsed_total": 80}}),
        encoding="utf-8",
    )
    (source_dir / "errors.jsonl").write_text("", encoding="utf-8")

    payload = monitoring.evaluate_results(
        [
            {
                "source": "aihm",
                "status": "success",
                "run_summary_path": str(source_dir / "run_summary.json"),
                "source_run_summary": {
                    "documents": {
                        "downloaded_ok": 80,
                        "skipped": 0,
                        "duplicates": 0,
                        "failed": 0,
                    }
                },
            }
        ],
        state_path=state_path,
        alert_log_path=tmp_path / "alerts.jsonl",
        error_rate_threshold=0.05,
        coverage_drop_threshold=0.05,
    )

    assert len(payload["alerts"]) == 1
    assert payload["alerts"][0]["code"] == "coverage_drop_detected"


def test_evaluate_results_marks_first_run_sources_without_coverage_drop(tmp_path: Path):
    source_dir = tmp_path / "data" / "raw" / "aihm"
    source_dir.mkdir(parents=True)
    (source_dir / "coverage_report.json").write_text(
        json.dumps({"summary": {"expected_total": 10, "parsed_total": 10}}),
        encoding="utf-8",
    )
    (source_dir / "errors.jsonl").write_text("", encoding="utf-8")

    payload = monitoring.evaluate_results(
        [
            {
                "source": "aihm",
                "status": "success",
                "run_summary_path": str(source_dir / "run_summary.json"),
                "source_run_summary": {
                    "documents": {
                        "downloaded_ok": 10,
                        "skipped": 0,
                        "duplicates": 0,
                        "failed": 0,
                    }
                },
            }
        ],
        state_path=tmp_path / "monitoring_state.json",
        alert_log_path=tmp_path / "alerts.jsonl",
        error_rate_threshold=0.05,
        coverage_drop_threshold=0.05,
    )

    assert payload["alerts"] == []
    assert payload["first_run_sources"] == ["aihm"]
    assert payload["sources"][0]["baseline_initialized"] is False


def test_evaluate_results_merges_existing_sources_in_state(tmp_path: Path):
    state_path = tmp_path / "monitoring_state.json"
    state_path.write_text(
        json.dumps(
            {
                "sources": {
                    "aihm": {"coverage_ratio": 0.9},
                    "kms": {"coverage_ratio": 0.8},
                }
            }
        ),
        encoding="utf-8",
    )

    source_dir = tmp_path / "data" / "raw" / "aihm"
    source_dir.mkdir(parents=True)
    (source_dir / "coverage_report.json").write_text(
        json.dumps({"summary": {"expected_total": 10, "parsed_total": 10}}),
        encoding="utf-8",
    )
    (source_dir / "errors.jsonl").write_text("", encoding="utf-8")

    monitoring.evaluate_results(
        [
            {
                "source": "aihm",
                "status": "success",
                "run_summary_path": str(source_dir / "run_summary.json"),
                "source_run_summary": {
                    "documents": {
                        "downloaded_ok": 10,
                        "skipped": 0,
                        "duplicates": 0,
                        "failed": 0,
                    }
                },
            }
        ],
        state_path=state_path,
        alert_log_path=tmp_path / "alerts.jsonl",
    )

    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert "aihm" in saved["sources"]
    assert "kms" in saved["sources"]


def test_dispatch_alerts_file_writes_output(tmp_path: Path):
    target = tmp_path / "alert.txt"
    monitoring.dispatch_alerts(
        [{"level": "warning", "source": "aihm", "code": "coverage_drop_detected", "message": "drop"}],
        mode="file",
        target=str(target),
    )

    assert "coverage_drop_detected" in target.read_text(encoding="utf-8")


def test_dispatch_alerts_webhook_retries(monkeypatch):
    attempts = {"count": 0}

    def fake_urlopen(req, timeout=15):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise RuntimeError("temporary")

        class DummyResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        return DummyResponse()

    monkeypatch.setattr(monitoring.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(monitoring.time, "sleep", lambda *_args, **_kwargs: None)

    monitoring.dispatch_alerts(
        [{"level": "warning", "source": "aihm", "code": "coverage_drop_detected", "message": "drop"}],
        mode="webhook",
        target="https://example.invalid/webhook",
    )

    assert attempts["count"] == 3
