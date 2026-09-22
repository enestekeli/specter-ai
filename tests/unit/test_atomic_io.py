"""
Unit tests - atomic_io (specter/core/atomic_io.py)
Calistir: pytest tests/unit/test_atomic_io.py -v
"""

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.atomic_io import atomic_append_jsonl, atomic_write_bytes, atomic_write_json


class TestAtomicWriteJson:
    def test_atomic_write_json_persists_payload(self, tmp_path):
        path = tmp_path / "state.json"
        payload = {"name": "specter", "count": 2}

        atomic_write_json(path, payload)

        assert json.loads(path.read_text(encoding="utf-8")) == payload
        assert path.with_suffix(path.suffix + ".tmp").exists() is False

    def test_atomic_write_json_keeps_original_on_crash(self, tmp_path, monkeypatch):
        path = tmp_path / "state.json"
        original = {"stable": True}
        path.write_text(json.dumps(original), encoding="utf-8")

        def crash_replace(self, target):
            raise RuntimeError("simulated replace crash")

        monkeypatch.setattr(Path, "replace", crash_replace)

        with pytest.raises(RuntimeError, match="simulated replace crash"):
            atomic_write_json(path, {"stable": False})

        assert json.loads(path.read_text(encoding="utf-8")) == original
        assert path.with_suffix(path.suffix + ".tmp").exists() is True


class TestAtomicWriteBytes:
    def test_atomic_write_bytes_uses_part_and_persists(self, tmp_path):
        path = tmp_path / "doc.pdf"
        content = b"%PDF-1.7 sample"

        atomic_write_bytes(path, content)

        assert path.read_bytes() == content
        assert path.with_suffix(path.suffix + ".part").exists() is False

    def test_atomic_write_bytes_keeps_original_on_crash(self, tmp_path, monkeypatch):
        import os
        path = tmp_path / "doc.pdf"
        original = b"old-bytes"
        path.write_bytes(original)

        def crash_replace(src, dst):
            raise RuntimeError("simulated replace crash")

        monkeypatch.setattr(os, "replace", crash_replace)
        monkeypatch.setattr("shutil.move", crash_replace)

        with pytest.raises(RuntimeError, match="simulated replace crash"):
            atomic_write_bytes(path, b"new-bytes")

        assert path.read_bytes() == original
        assert path.with_suffix(path.suffix + ".part").exists() is True


class TestAtomicAppendJsonl:
    def test_atomic_append_jsonl_appends_multiple_records(self, tmp_path):
        path = tmp_path / "events.jsonl"

        atomic_append_jsonl(path, {"id": 1, "name": "ilk"})
        atomic_append_jsonl(path, {"id": 2, "name": "ikinci"})

        lines = path.read_text(encoding="utf-8").splitlines()
        assert [json.loads(line) for line in lines] == [
            {"id": 1, "name": "ilk"},
            {"id": 2, "name": "ikinci"},
        ]

    def test_atomic_append_jsonl_writes_newline_terminated_records(self, tmp_path):
        path = tmp_path / "events.jsonl"

        atomic_append_jsonl(path, {"ok": True})

        content = path.read_text(encoding="utf-8")
        assert content.endswith("\n")
