from __future__ import annotations

import argparse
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

    assert path == ROOT / "data" / "raw" / "kararlar" / "aym_norm" / "run_summary.json"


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
    assert result["status_origin"] == "run_summary"
    assert result["run_summary_exists"] is True
    assert result["source_run_summary"] == {"status": "partial"}
    assert result["timeout_seconds"] > 0
    assert result["stdout_path"].endswith(".log")
    assert result["stderr_path"].endswith(".log")


def test_run_single_source_falls_back_to_returncode_status(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    summary_path = tmp_path / "run_summary.json"

    monkeypatch.setattr(run_all.run_source, "build_command", lambda *args, **kwargs: [sys.executable, "dummy.py"])
    monkeypatch.setattr(
        run_all.subprocess,
        "run",
        lambda *args, **kwargs: type("Completed", (), {"returncode": 1, "stdout": "", "stderr": "boom"})(),
    )
    monkeypatch.setattr(run_all, "source_run_summary_path", lambda source: summary_path)

    result = run_all.run_single_source("kms")

    assert result["status"] == "failed"
    assert result["status_origin"] == "returncode_fallback"


def test_run_single_source_marks_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    summary_path = tmp_path / "run_summary.json"

    monkeypatch.setattr(run_all.run_source, "build_command", lambda *args, **kwargs: [sys.executable, "dummy.py"])
    monkeypatch.setattr(run_all, "_tee_process", lambda *args, **kwargs: (124, True))
    monkeypatch.setattr(run_all, "source_run_summary_path", lambda source: summary_path)

    result = run_all.run_single_source("kms")

    assert result["status"] == "failed"
    assert result["status_origin"] == "subprocess_timeout"
    assert result["timed_out"] is True
    assert result["returncode"] == 124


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


def test_build_global_summary_includes_status_origin():
    started_at = datetime(2026, 4, 5, 10, 0, 0)
    finished_at = datetime(2026, 4, 5, 10, 5, 0)
    payload = run_all.build_global_summary(
        [
            {
                "source": "kms",
                "status": "success",
                "status_origin": "run_summary",
                "returncode": 0,
                "duration_seconds": 10.0,
                "run_summary_path": "a",
                "run_summary_exists": True,
            }
        ],
        started_at=started_at,
        finished_at=finished_at,
    )

    assert payload["results"][0]["status_origin"] == "run_summary"
    assert payload["results"][0]["stdout_path"] is None
    assert payload["results"][0]["stderr_path"] is None


def test_source_output_dir_comes_from_shared_registry():
    path = run_all.source_output_dir("rekabet")

    assert path == ROOT / "data" / "raw" / "kararlar" / "rekabet_kurumu"


def test_resolve_requested_sources_defaults_to_all_sources():
    assert run_all.resolve_requested_sources(None, None) == run_all.source_keys()


def test_resolve_requested_sources_can_expand_readiness_groups():
    assert run_all.resolve_requested_sources(None, ["implemented"]) == [
        "bddk",
        "danistay",
        "kik",
        "kms",
        "kvkk",
        "rekabet",
        "rtuk",
        "tihek",
        "yargitay",
    ]


def test_resolve_requested_sources_unions_explicit_and_grouped_sources():
    assert run_all.resolve_requested_sources(["spk"], ["implemented"]) == [
        "bddk",
        "danistay",
        "kik",
        "kms",
        "kvkk",
        "rekabet",
        "rtuk",
        "spk",
        "tihek",
        "yargitay",
    ]


def test_safe_terminal_write_falls_back_on_encoding_error(monkeypatch: pytest.MonkeyPatch):
    writes: list[bytes] = []

    class FakeBuffer:
        def write(self, data: bytes):
            writes.append(data)

    class FakeStdout:
        encoding = "cp1254"
        buffer = FakeBuffer()

        def write(self, _value: str):
            raise UnicodeEncodeError("cp1254", "\ufffd", 0, 1, "boom")

        def flush(self):
            return None

    monkeypatch.setattr(run_all.sys, "stdout", FakeStdout())

    run_all._safe_terminal_write("x\ufffd")

    assert writes


def test_retry_failed_results_retries_failed_source(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, int]] = []

    def fake_run_single_source(source, **kwargs):
        attempt = kwargs.get("attempt", 1)
        calls.append((source, attempt))
        return {
            "source": source,
            "status": "success" if attempt == 2 else "failed",
            "returncode": 0 if attempt == 2 else 1,
            "attempt": attempt,
            "duration_seconds": 1.0,
            "run_summary_path": "a",
            "run_summary_exists": True,
            "status_origin": "run_summary",
            "timed_out": False,
            "stdout_path": None,
            "stderr_path": None,
        }

    monkeypatch.setattr(run_all, "run_single_source", fake_run_single_source)
    monkeypatch.setattr(run_all.time, "sleep", lambda *_args, **_kwargs: None)

    results = run_all.retry_failed_results(
        [{"source": "kms", "status": "failed"}],
        retries=2,
        retry_backoff_seconds=0.1,
        dry_run=False,
        limit=None,
        passthrough=[],
        print_command=False,
    )

    assert calls == [("kms", 2)]
    assert results[0]["status"] == "success"


def test_main_returns_failure_when_status_failed_even_if_returncode_zero(monkeypatch: pytest.MonkeyPatch):
    args = argparse.Namespace(
        sources=["kms"],
        dry_run=False,
        limit=None,
        parallel=1,
        quiet=False,
        notify=None,
        notify_target=None,
        alert=None,
        alert_target=None,
        error_threshold=0.05,
        coverage_drop_threshold=0.05,
        print_commands=False,
        retry_failed=0,
        retry_backoff_seconds=0.1,
    )

    monkeypatch.setattr(run_all, "parse_args", lambda: (args, []))
    monkeypatch.setattr(
        run_all,
        "run_single_source",
        lambda *args, **kwargs: {
            "source": "kms",
            "status": "failed",
            "returncode": 0,
            "duration_seconds": 1.0,
            "run_summary_path": "a",
            "run_summary_exists": True,
            "status_origin": "run_summary",
            "timed_out": False,
            "stdout_path": None,
            "stderr_path": None,
        },
    )
    monkeypatch.setattr(run_all, "write_global_summary", lambda payload: Path("dummy.json"))
    monkeypatch.setattr(
        run_all,
        "evaluate_results",
        lambda *args, **kwargs: {"alerts": [], "sources": []},
    )

    assert run_all.main() == 1
