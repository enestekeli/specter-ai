from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import run_all


def test_source_run_summary_path_uses_expected_output_root():
    path = run_all.source_run_summary_path("aym_norm")

    assert path == ROOT / "data" / "raw" / "aym_norm_kararlar" / "run_summary.json"


def test_build_global_summary_aggregates_status_counts():
    started_at = datetime(2026, 4, 5, 10, 0, 0)
    finished_at = datetime(2026, 4, 5, 10, 5, 0)
    payload = run_all.build_global_summary(
        [
            {"source": "kms", "status": "success", "returncode": 0, "duration_seconds": 10.0, "run_summary_path": "a", "run_summary_exists": True},
            {"source": "aihm", "status": "partial", "returncode": 0, "duration_seconds": 20.0, "run_summary_path": "b", "run_summary_exists": True},
            {"source": "mevzuatgov", "status": "failed", "returncode": 1, "duration_seconds": 30.0, "run_summary_path": "c", "run_summary_exists": False},
        ],
        started_at=started_at,
        finished_at=finished_at,
        parallel=2,
    )

    assert payload["status"] == "failed"
    assert payload["status_counts"] == {"success": 1, "partial": 1, "failed": 1}
    assert payload["parallelism"] == 2


def test_write_global_summary_writes_json(tmp_path: Path):
    payload = {"status": "success", "status_counts": {"success": 1, "partial": 0, "failed": 0}, "sources_total": 1, "duration_seconds": 1.2}
    path = run_all.write_global_summary(payload, tmp_path / "global_run_summary.json")

    assert json.loads(path.read_text(encoding="utf-8"))["status"] == "success"


def test_notify_file_requires_target_and_writes_message(tmp_path: Path):
    payload = {"status": "success", "status_counts": {"success": 2, "partial": 0, "failed": 0}, "sources_total": 2, "duration_seconds": 3.4}
    target = tmp_path / "notify.txt"

    run_all.notify(payload, mode="file", target=str(target))

    assert "run_all status=success" in target.read_text(encoding="utf-8")


def test_run_single_source_reads_generated_run_summary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    summary_path = tmp_path / "run_summary.json"
    summary_path.write_text(json.dumps({"status": "partial"}), encoding="utf-8")

    monkeypatch.setattr(run_all.run_source, "build_command", lambda *args, **kwargs: [sys.executable, "dummy.py"])
    monkeypatch.setattr(
        run_all.subprocess,
        "run",
        lambda *args, **kwargs: type("Completed", (), {"returncode": 0, "stdout": "ok", "stderr": ""})(),
    )
    monkeypatch.setattr(run_all, "source_run_summary_path", lambda source: summary_path)

    result = run_all.run_single_source("kms")

    assert result["status"] == "partial"
    assert result["run_summary_exists"] is True
    assert result["source_run_summary"] == {"status": "partial"}


def test_build_global_summary_can_be_extended_with_monitoring():
    started_at = datetime(2026, 4, 5, 10, 0, 0)
    finished_at = datetime(2026, 4, 5, 10, 5, 0)
    payload = run_all.build_global_summary(
        [{"source": "kms", "status": "success", "returncode": 0, "duration_seconds": 10.0, "run_summary_path": "a", "run_summary_exists": True}],
        started_at=started_at,
        finished_at=finished_at,
    )
    payload["monitoring"] = {"alerts_count": 1}

    assert payload["monitoring"]["alerts_count"] == 1
