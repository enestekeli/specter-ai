from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .atomic_io import atomic_write_json


def write_run_summary(output_dir: Path, payload: dict[str, Any]) -> Path:
    destination = Path(output_dir) / "run_summary.json"
    atomic_write_json(destination, payload)
    return destination


def write_json_artifact(
    output_dir: Path,
    filename: str,
    *,
    payload: dict[str, Any] | list[Any] | None = None,
    source_path: Path | None = None,
    default_payload: dict[str, Any] | list[Any] | None = None,
) -> Path:
    destination = Path(output_dir) / filename
    if payload is None and source_path is not None and Path(source_path).exists():
        payload = json.loads(Path(source_path).read_text(encoding="utf-8"))
    if payload is None:
        payload = default_payload if default_payload is not None else {}
    atomic_write_json(destination, payload)
    return destination


def ensure_jsonl_artifact(output_dir: Path, filename: str, *, source_path: Path | None = None) -> Path:
    destination = Path(output_dir) / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    if source_path is not None and Path(source_path).exists():
        destination.write_text(Path(source_path).read_text(encoding="utf-8"), encoding="utf-8")
        return destination
    destination.touch(exist_ok=True)
    return destination


def build_manifest_index(
    *,
    source: str,
    manifest_scope: str,
    unit_type: str,
    manifests: list[dict[str, Any]] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    return {
        "manifest_version": 1,
        "source": source,
        "manifest_scope": manifest_scope,
        "unit_type": unit_type,
        "generated_at": generated_at or datetime.now().isoformat(),
        "manifests": manifests or [],
    }
