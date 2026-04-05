"""
Unit tests - Checkpoint (specter/core/checkpoint.py)
Calistir: pytest tests/unit/test_checkpoint.py -v
"""

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.checkpoint import Checkpoint


@pytest.fixture
def checkpoint(tmp_path):
    return Checkpoint(tmp_path / "checkpoint.json", save_every=1000)


class TestCheckpointCore:
    def test_mark_and_is_done(self, checkpoint):
        assert checkpoint.is_done("item-1") is False
        checkpoint.mark("item-1", had_artifact=True)
        assert checkpoint.is_done("item-1") is True

    def test_mark_is_duplicate_safe(self, checkpoint):
        checkpoint.mark("item-1", had_artifact=True)
        checkpoint.mark("item-1", had_artifact=True)

        snap = checkpoint.snapshot()
        assert snap["stats"]["completed_count"] == 1
        assert snap["stats"]["artifact_count"] == 1

    def test_mark_page_and_is_page_done(self, checkpoint):
        assert checkpoint.is_page_done(3) is False
        checkpoint.mark_page(3)
        assert checkpoint.is_page_done(3) is True

    def test_flush_persists_snapshot(self, checkpoint):
        checkpoint.mark("item-1", had_artifact=True)
        checkpoint.mark_page(5)
        checkpoint.flush()

        saved = json.loads(checkpoint.path.read_text(encoding="utf-8"))
        assert saved["version"] == 1
        assert saved["completed_keys"] == ["item-1"]
        assert saved["completed_pages"] == [5]
        assert saved["stats"] == {
            "completed_count": 1,
            "artifact_count": 1,
        }

    def test_reset_clears_state_and_persists(self, checkpoint):
        checkpoint.mark("item-1", had_artifact=True)
        checkpoint.mark_page(2)
        checkpoint.reset()

        assert checkpoint.snapshot() == {
            "version": 1,
            "completed_keys": [],
            "completed_pages": [],
            "stats": {
                "completed_count": 0,
                "artifact_count": 0,
            },
        }
        saved = json.loads(checkpoint.path.read_text(encoding="utf-8"))
        assert saved["completed_keys"] == []
        assert saved["completed_pages"] == []

    def test_dirty_ops_triggers_save_every_threshold(self, tmp_path):
        cp = Checkpoint(tmp_path / "checkpoint.json", save_every=2)
        cp.mark("item-1")
        assert cp.path.exists() is False
        cp.mark_page(9)

        assert cp.path.exists() is True
        saved = json.loads(cp.path.read_text(encoding="utf-8"))
        assert saved["completed_keys"] == ["item-1"]
        assert saved["completed_pages"] == [9]


class TestCheckpointMigrationAndCrashSafety:
    def test_loads_legacy_aihm_aym_shape(self, tmp_path):
        path = tmp_path / "legacy_checkpoint.json"
        path.write_text(
            json.dumps(
                {
                    "tamamlanan_kararlar": ["k2", "k1"],
                    "tamamlanan_sayfalar": [4, 1],
                    "toplam_karar": 2,
                    "toplam_pdf": 1,
                }
            ),
            encoding="utf-8",
        )

        cp = Checkpoint(path)

        assert cp.is_done("k1") is True
        assert cp.is_page_done(4) is True
        assert cp.snapshot()["stats"] == {
            "completed_count": 2,
            "artifact_count": 1,
        }

    def test_invalid_json_falls_back_to_empty_state(self, tmp_path):
        path = tmp_path / "broken_checkpoint.json"
        path.write_text("{broken", encoding="utf-8")

        cp = Checkpoint(path)

        assert cp.snapshot() == {
            "version": 1,
            "completed_keys": [],
            "completed_pages": [],
            "stats": {
                "completed_count": 0,
                "artifact_count": 0,
            },
        }

    def test_atomic_write_keeps_existing_file_on_crash(self, tmp_path, monkeypatch):
        path = tmp_path / "checkpoint.json"
        original = {
            "version": 1,
            "completed_keys": ["stable"],
            "completed_pages": [1],
            "stats": {
                "completed_count": 1,
                "artifact_count": 1,
            },
        }
        path.write_text(json.dumps(original), encoding="utf-8")

        cp = Checkpoint(path, save_every=1000)
        cp.mark("new-item", had_artifact=True)

        def crash_before_replace(payload):
            tmp_path_local = path.with_suffix(path.suffix + ".tmp")
            tmp_path_local.write_text(json.dumps(payload), encoding="utf-8")
            raise RuntimeError("simulated crash")

        monkeypatch.setattr(cp, "_write_snapshot", crash_before_replace)

        with pytest.raises(RuntimeError, match="simulated crash"):
            cp.flush()

        saved = json.loads(path.read_text(encoding="utf-8"))
        assert saved == original
        assert path.with_suffix(path.suffix + ".tmp").exists() is True
