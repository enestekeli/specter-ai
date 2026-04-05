"""
Unit tests - removed registry (specter/core/removed_registry.py)
Calistir: pytest tests/unit/test_removed_registry.py -v
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.removed_registry import RemovedEvent, RemovedRegistry


def _read_lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_record_removed_is_append_only_and_deduplicated(tmp_path):
    registry = RemovedRegistry(tmp_path / "removed_docs.jsonl")

    first = registry.record_removed(
        "doc-1",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
        title="Belge A",
    )
    second = registry.record_removed(
        "doc-1",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
        title="Belge A",
    )

    assert first is not None
    assert second is None
    assert registry.get_status("doc-1") == "removed"
    assert registry.removed_count == 1
    assert len(_read_lines(registry.path)) == 1


def test_record_restored_requires_prior_removed(tmp_path):
    registry = RemovedRegistry(tmp_path / "removed_docs.jsonl")

    assert (
        registry.record_restored(
            "doc-1",
            source="kms",
            unit_key="24301050",
            unit_label="Ornek Kurum",
            title="Belge A",
        )
        is None
    )

    registry.record_removed(
        "doc-1",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
        title="Belge A",
    )
    restored = registry.record_restored(
        "doc-1",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
        title="Belge A",
    )

    assert restored is not None
    assert registry.get_status("doc-1") == "restored"
    assert registry.removed_count == 0
    assert registry.restored_count == 1
    assert [line["event"] for line in _read_lines(registry.path)] == ["removed", "restored"]


def test_confirmed_gone_updates_last_known_state(tmp_path):
    registry = RemovedRegistry(tmp_path / "removed_docs.jsonl")
    registry.record_removed(
        "doc-1",
        source="mevzuatgov",
        unit_key="kanun",
        unit_label="Kanun",
        title="Belge A",
    )

    event = registry.record_confirmed_gone(
        "doc-1",
        source="mevzuatgov",
        unit_key="kanun",
        unit_label="Kanun",
        title="Belge A",
    )

    assert event is not None
    assert registry.get_status("doc-1") == "confirmed_gone"
    assert registry.confirmed_gone_count == 1
    assert [line["event"] for line in _read_lines(registry.path)] == ["removed", "confirmed_gone"]


def test_load_recovers_last_state_and_ignores_broken_jsonl_lines(tmp_path):
    path = tmp_path / "removed_docs.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "timestamp": "2026-04-05T10:00:00",
                        "event": "removed",
                        "source": "kms",
                        "doc_id": "doc-1",
                        "unit_key": "24301050",
                        "unit_label": "Ornek Kurum",
                        "title": "Belge A",
                    }
                ),
                "{broken",
                json.dumps(
                    {
                        "timestamp": "2026-04-05T10:10:00",
                        "event": "restored",
                        "source": "kms",
                        "doc_id": "doc-1",
                        "unit_key": "24301050",
                        "unit_label": "Ornek Kurum",
                        "title": "Belge A",
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    registry = RemovedRegistry(path)

    assert registry.get_status("doc-1") == "restored"
    assert registry.restored_count == 1


def test_append_accepts_structured_event_payload(tmp_path):
    registry = RemovedRegistry(tmp_path / "removed_docs.jsonl")

    event = registry.append(
        RemovedEvent(
            event="removed",
            doc_id="doc-2",
            source="mevzuatgov",
            unit_key="yonetmelik",
            unit_label="Yonetmelik",
            title="Belge B",
            extra={"legacy_key": "legacy-value"},
        )
    )

    line = _read_lines(registry.path)[0]
    assert event.event == "removed"
    assert line["legacy_key"] == "legacy-value"
    assert registry.state() == {"doc-2": "removed"}
