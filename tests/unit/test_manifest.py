"""
Unit tests - manifest (specter/core/manifest.py)
Calistir: pytest tests/unit/test_manifest.py -v
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.manifest import Manifest


def test_diff_new_removed_unchanged(tmp_path):
    manifest = Manifest(
        tmp_path / "manifest.json",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
    )
    manifest.save(
        [
            {"doc_id": "1", "title": "A", "url": "/1"},
            {"doc_id": "2", "title": "B", "url": "/2"},
        ],
        fetched_at="2026-04-05T10:00:00",
    )

    diff = manifest.diff(
        [
            {"doc_id": "2", "title": "B", "url": "/2"},
            {"doc_id": "3", "title": "C", "url": "/3"},
        ]
    )

    assert diff.new == [{"doc_id": "3", "title": "C", "url": "/3"}]
    assert diff.removed == [{"doc_id": "1", "title": "A", "url": "/1"}]
    assert diff.unchanged == [{"doc_id": "2", "title": "B", "url": "/2"}]


def test_ttl_freshness(tmp_path):
    manifest = Manifest(
        tmp_path / "manifest.json",
        source="kms",
        unit_key="24301050",
        unit_label="Ornek Kurum",
    )
    manifest.save([], fetched_at="2026-04-04T10:30:00")

    assert manifest.is_fresh(2, now=datetime(2026, 4, 5, 10, 30, 0)) is True
    assert manifest.is_fresh(0, now=datetime(2026, 4, 5, 10, 30, 0)) is False
    assert manifest.is_fresh(1, now=datetime(2026, 4, 7, 10, 30, 1)) is False


def test_load_legacy_manifest_shape(tmp_path):
    path = tmp_path / "legacy_manifest.json"
    path.write_text(
        json.dumps(
            {
                "kurum_id": "24301050",
                "kurum_adi": "Ornek Kurum",
                "docs": [{"doc_id": "1", "title": "A", "url": "/1"}],
                "cekme_tarihi": "2026-04-05T10:30:00",
            }
        ),
        encoding="utf-8",
    )
    manifest = Manifest(path, source="kms", unit_key="24301050", unit_label="Ornek Kurum")

    payload = manifest.load()

    assert payload is not None
    assert payload["unit_key"] == "24301050"
    assert payload["unit_label"] == "Ornek Kurum"
    assert payload["documents"] == [{"doc_id": "1", "title": "A", "url": "/1"}]


def test_save_writes_canonical_shape(tmp_path):
    path = tmp_path / "manifest.json"
    manifest = Manifest(path, source="mevzuatgov", unit_key="kanun", unit_label="Kanun")

    payload = manifest.save(
        [{"doc_id": "1", "title": "X", "url": "/x"}],
        fetched_at="2026-04-05T10:30:00",
    )

    assert payload == json.loads(path.read_text(encoding="utf-8"))
    assert payload["manifest_version"] == 1
    assert payload["source"] == "mevzuatgov"
    assert payload["unit_key"] == "kanun"
    assert payload["documents"][0]["doc_id"] == "1"
