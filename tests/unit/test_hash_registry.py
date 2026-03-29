"""
Unit tests — HashRegistry (scrapers/mevzuat_downloader.py)
Çalıştır: pytest tests/unit/test_hash_registry.py -v
"""
import hashlib
import json
import tempfile
from pathlib import Path

import pytest
import sys
sys.path.insert(0, str(Path(__file__).parent.parent.parent / "scrapers"))
from mevzuat_downloader import HashRegistry


@pytest.fixture
def tmp_file(tmp_path):
    """Test için geçici dosya ve içerik."""
    p = tmp_path / "doc.pdf"
    p.write_bytes(b"specter test content")
    return p


@pytest.fixture
def registry(tmp_path):
    return HashRegistry(tmp_path / "hash.json")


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
        """Boyut+mtime eşleşiyorsa hash hesaplanmadan False döner."""
        p = tmp_path / "doc3.pdf"
        content = b"x" * 5000
        p.write_bytes(content)
        registry.check_and_register(p, "doc_3", "kurum")
        # İkinci has_changed — mtime+size cache'li, hash hesaplanmamalı
        result = registry.has_changed(p, "doc_3")
        assert result is False

    def test_v2_md5_lazy_migration(self, tmp_path):
        """v2 (MD5) registry yüklenince has_changed lazy SHA-256'ya migrate eder."""
        p = tmp_path / "legacy.pdf"
        content = b"legacy content"
        p.write_bytes(content)

        md5 = hashlib.md5(content).hexdigest()
        expected_sha256 = sha256(content)

        reg_path = tmp_path / "hash.json"
        reg_path.write_text(json.dumps({
            "by_hash": {md5: {"doc_id": "d_old", "path": str(p), "kurum": "k"}},
            "by_doc_id": {"d_old": md5}
        }))

        hr = HashRegistry(reg_path)
        changed = hr.has_changed(p, "d_old")

        assert changed is False
        assert hr.doc_index["d_old"] == expected_sha256  # migrate edildi
        saved = json.loads(reg_path.read_text())
        assert saved.get("version") == 3


class TestCheckAndRegister:
    def test_new_file_returns_none(self, registry, tmp_file):
        assert registry.check_and_register(tmp_file, "doc_1", "kurum") is None

    def test_duplicate_returns_original_path(self, registry, tmp_path):
        content = b"duplicate content"
        p1 = tmp_path / "orig.pdf"
        p2 = tmp_path / "dup.pdf"
        p1.write_bytes(content)
        p2.write_bytes(content)

        registry.check_and_register(p1, "doc_orig", "kurum")
        result = registry.check_and_register(p2, "doc_dup", "kurum")
        assert result == str(p1)

    def test_stores_size_and_mtime(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        digest = sha256(b"specter test content")
        meta = registry.data[digest]
        assert meta["size"] is not None
        assert meta["mtime"] is not None

    def test_save_v3_format(self, registry, tmp_file):
        registry.check_and_register(tmp_file, "doc_1", "kurum")
        registry.flush()
        saved = json.loads(registry.path.read_text())
        assert saved["version"] == 3
        assert saved["algo"] == "sha256"
