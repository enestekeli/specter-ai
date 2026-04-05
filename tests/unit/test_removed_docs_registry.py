"""
Unit tests — RemovedDocsRegistry (scrapers/mevzuat_downloader.py)
Çalıştır: pytest tests/unit/test_removed_docs_registry.py -v
"""
import json
from pathlib import Path

import pytest
import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "sources" / "kms"))
from mevzuat_downloader import RemovedDocsRegistry


@pytest.fixture
def registry(tmp_path):
    return RemovedDocsRegistry(tmp_path / "removed.jsonl")


class TestRecordRemoved:
    def test_first_removal_written(self, registry):
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        assert registry.removed_count == 1

    def test_duplicate_removal_not_written(self, registry):
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        lines = [l for l in registry.path.read_text().strip().split("\n") if l]
        assert len(lines) == 1

    def test_state_set_to_removed(self, registry):
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        assert registry.state["doc_1"] == "removed"


class TestRecordRestored:
    def test_restore_after_removal(self, registry):
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        registry.record_restored("doc_1", "k1", "Kurum", "Belge")
        assert registry.state["doc_1"] == "restored"
        assert registry.removed_count == 0
        assert registry.restored_count == 1

    def test_duplicate_restore_not_written(self, registry):
        registry.record_removed("doc_1", "k1", "Kurum", "Belge")
        registry.record_restored("doc_1", "k1", "Kurum", "Belge")
        registry.record_restored("doc_1", "k1", "Kurum", "Belge")
        lines = [l for l in registry.path.read_text().strip().split("\n") if l]
        assert len(lines) == 2  # 1 removed + 1 restored

    def test_restore_without_prior_removal_ignored(self, registry):
        registry.record_restored("doc_1", "k1", "Kurum", "Belge")
        assert registry.path.exists() is False  # hiç yazılmadı


class TestStartupStateRecovery:
    def test_state_loaded_from_file(self, tmp_path):
        p = tmp_path / "removed.jsonl"
        r1 = RemovedDocsRegistry(p)
        r1.record_removed("doc_A", "k1", "Kurum", "Belge")

        r2 = RemovedDocsRegistry(p)
        assert r2.state.get("doc_A") == "removed"
        assert r2.removed_count == 1

    def test_dedup_across_sessions(self, tmp_path):
        p = tmp_path / "removed.jsonl"
        r1 = RemovedDocsRegistry(p)
        r1.record_removed("doc_A", "k1", "Kurum", "Belge")

        r2 = RemovedDocsRegistry(p)
        r2.record_removed("doc_A", "k1", "Kurum", "Belge")  # duplicate
        lines = [l for l in p.read_text().strip().split("\n") if l]
        assert len(lines) == 1

    def test_events_order_preserved(self, tmp_path):
        p = tmp_path / "removed.jsonl"
        r = RemovedDocsRegistry(p)
        r.record_removed("doc_B", "k1", "Kurum", "Belge")
        r.record_restored("doc_B", "k1", "Kurum", "Belge")

        r2 = RemovedDocsRegistry(p)
        assert r2.state["doc_B"] == "restored"
