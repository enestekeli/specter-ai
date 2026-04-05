"""
Unit tests - HashRegistry (specter/core/hash_registry.py)
Calistir: pytest tests/unit/test_hash_registry.py -v
"""

import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.hash_registry import HashRegistry


@pytest.fixture
def tmp_file(tmp_path):
    p = tmp_path / "doc.pdf"
    p.write_bytes(b"specter test content")
    return p


@pytest.fixture
def registry(tmp_path):
    return HashRegistry(tmp_path / "hash.json", save_every=1000)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class TestCompute:
    def test_sha256_64_chars(self, tmp_file):
        digest = HashRegistry.compute(tmp_file)
        assert len(digest) == 64

    def test_known_hash(self, tmp_file):
        expected = sha256(b"specter test content")
        assert HashRegistry.compute(tmp_file) == expected


class TestHasChanged:
    def test_unknown_doc_returns_true(self, registry, tmp_file):
        assert registry.has_changed(tmp_file, "doc_1") is True

    def test_registered_same_content_returns_false(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        assert registry.has_changed(tmp_file, "doc_1") is False

    def test_changed_content_returns_true(self, registry, tmp_path):
        p = tmp_path / "doc2.pdf"
        p.write_bytes(b"original")
        registry.check_and_register(p, "doc_2", "kurum")
        p.write_bytes(b"modified content")
        assert registry.has_changed(p, "doc_2") is True

    def test_mtime_prefilter_fast_path(self, registry, tmp_path):
        p = tmp_path / "doc3.pdf"
        content = b"x" * 5000
        p.write_bytes(content)
        registry.check_and_register(p, "doc_3", "kurum")
        assert registry.has_changed(p, "doc_3") is False

    def test_v2_md5_lazy_migration(self, tmp_path):
        p = tmp_path / "legacy.pdf"
        content = b"legacy content"
        p.write_bytes(content)

        md5 = hashlib.md5(content).hexdigest()
        expected_sha256 = sha256(content)
        reg_path = tmp_path / "hash.json"
        reg_path.write_text(
            json.dumps(
                {
                    "by_hash": {md5: {"doc_id": "d_old", "path": str(p), "kurum": "k"}},
                    "by_doc_id": {"d_old": md5},
                }
            )
        )

        hr = HashRegistry(reg_path)
        changed = hr.has_changed(p, "d_old")

        assert changed is False
        assert hr.doc_index["d_old"] == expected_sha256
        saved = json.loads(reg_path.read_text())
        assert saved.get("version") == 4
        assert saved["by_item_id"]["d_old"] == expected_sha256

    def test_v1_plain_dict_migration_loads_indexes(self, tmp_path):
        p = tmp_path / "legacy_v1.pdf"
        p.write_bytes(b"legacy-v1")
        digest = hashlib.md5(b"legacy-v1").hexdigest()
        reg_path = tmp_path / "hash_v1.json"
        reg_path.write_text(
            json.dumps(
                {
                    digest: {
                        "doc_id": "doc_v1",
                        "path": str(p),
                        "kurum": "kurum_a",
                    }
                }
            )
        )

        hr = HashRegistry(reg_path)

        assert hr.doc_index["doc_v1"] == digest
        assert hr.get_entry("doc_v1")["source_key"] == "kurum_a"

    def test_v3_load_accepts_by_item_id(self, tmp_path):
        p = tmp_path / "modern.pdf"
        p.write_bytes(b"modern")
        digest = sha256(b"modern")
        reg_path = tmp_path / "hash_v3.json"
        reg_path.write_text(
            json.dumps(
                {
                    "version": 4,
                    "algo": "sha256",
                    "by_hash": {
                        digest: {
                            "item_id": "doc_modern",
                            "path": str(p),
                            "source_key": "kurum_x",
                            "size": len(b"modern"),
                            "mtime": 123.0,
                            "etag": "abc",
                            "last_modified": "xyz",
                        }
                    },
                    "by_item_id": {"doc_modern": digest},
                }
            )
        )

        hr = HashRegistry(reg_path)

        assert hr.get_known_hash("doc_modern") == digest
        assert hr.get_remote_meta("doc_modern") == {"etag": "abc", "last_modified": "xyz"}


class TestCheckAndRegister:
    def test_new_file_returns_registered_result(self, registry, tmp_file):
        result = registry.check_and_register(tmp_file, "doc_1", "kurum")

        assert result["status"] == "registered"
        assert result["digest"] == sha256(b"specter test content")

    def test_duplicate_returns_original_identity(self, registry, tmp_path):
        content = b"duplicate content"
        p1 = tmp_path / "orig.pdf"
        p2 = tmp_path / "dup.pdf"
        p1.write_bytes(content)
        p2.write_bytes(content)

        registry.check_and_register(p1, "doc_orig", "kurum")
        result = registry.check_and_register(p2, "doc_dup", "kurum")

        assert result["status"] == "duplicate"
        assert result["existing_item_id"] == "doc_orig"
        assert result["existing_path"] == str(p1)

    def test_stores_size_mtime_and_source_key(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        digest = sha256(b"specter test content")
        meta = registry.data[digest]

        assert meta["size"] is not None
        assert meta["mtime"] is not None
        assert meta["source_key"] == "kurum"

    def test_save_v4_format(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        registry.flush()
        saved = json.loads(registry.path.read_text())

        assert saved["version"] == 4
        assert saved["algo"] == "sha256"
        assert "by_item_id" in saved

    def test_old_digest_is_cleaned_when_item_changes(self, registry, tmp_path):
        p = tmp_path / "item.pdf"
        p.write_bytes(b"original")
        first = registry.check_and_register(p, "doc_x", "kurum")
        p.write_bytes(b"changed")
        second = registry.check_and_register(p, "doc_x", "kurum")

        assert first["status"] == "registered"
        assert second["status"] == "registered"
        assert len(registry.data) == 1
        assert registry.doc_index["doc_x"] == sha256(b"changed")

    def test_update_remote_meta_updates_existing_entry(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        registry.update_remote_meta("doc_1", etag="etag-1", last_modified="lm-1")

        assert registry.get_remote_meta("doc_1") == {
            "etag": "etag-1",
            "last_modified": "lm-1",
        }
