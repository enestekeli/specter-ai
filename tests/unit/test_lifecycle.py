"""
Unit tests - lifecycle helpers (specter/core/lifecycle.py)
Calistir: pytest tests/unit/test_lifecycle.py -v
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.lifecycle import (
    build_manifest_index,
    ensure_jsonl_artifact,
    write_json_artifact,
    write_run_summary,
)


def test_write_run_summary_creates_canonical_file(tmp_path):
    path = write_run_summary(tmp_path, {"source": "kms", "status": "success"})

    assert path == tmp_path / "run_summary.json"
    assert json.loads(path.read_text(encoding="utf-8"))["source"] == "kms"


def test_write_json_artifact_can_copy_existing_payload(tmp_path):
    source = tmp_path / "source.json"
    source.write_text(json.dumps({"ok": 1}), encoding="utf-8")

    destination = write_json_artifact(tmp_path / "out", "coverage_report.json", source_path=source)

    assert destination.name == "coverage_report.json"
    assert json.loads(destination.read_text(encoding="utf-8")) == {"ok": 1}


def test_ensure_jsonl_artifact_touches_empty_file_when_missing(tmp_path):
    destination = ensure_jsonl_artifact(tmp_path, "errors.jsonl")

    assert destination.exists()
    assert destination.read_text(encoding="utf-8") == ""


def test_build_manifest_index_uses_expected_shape():
    payload = build_manifest_index(
        source="mevzuatgov",
        manifest_scope="per_source_unit",
        unit_type="type",
        manifests=[{"unit_key": "kanun", "path": "kanun/manifest.json"}],
        generated_at="2026-04-05T12:00:00",
    )

    assert payload["source"] == "mevzuatgov"
    assert payload["manifest_scope"] == "per_source_unit"
    assert payload["manifests"][0]["unit_key"] == "kanun"
