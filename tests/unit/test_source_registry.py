from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from specter.source_registry import SOURCE_CONFIGS, readiness_levels, source_keys, source_keys_by_readiness


IGNORED_SOURCE_FILES = {
    ROOT / "sources" / "aym" / "aym_common.py",
    ROOT / "sources" / "__init__.py",
}


def test_source_registry_paths_exist():
    for config in SOURCE_CONFIGS.values():
        assert config.script_path.exists(), f"missing script for {config.key}: {config.script_path}"


def test_source_registry_covers_all_source_entrypoints():
    registered_paths = {config.script_path.resolve() for config in SOURCE_CONFIGS.values()}
    discovered_paths = {
        path.resolve()
        for path in (ROOT / "sources").rglob("*.py")
        if path.name != "__init__.py" and path.resolve() not in IGNORED_SOURCE_FILES
    }

    assert discovered_paths == registered_paths


def test_source_keys_are_sorted():
    assert source_keys() == sorted(SOURCE_CONFIGS)


def test_source_registry_exposes_readiness_groups():
    assert "implemented" in readiness_levels()
    assert "validated" in readiness_levels()
    assert source_keys_by_readiness("implemented") == ["bddk", "danistay", "kik", "kms", "kvkk", "rekabet", "rtuk", "tihek", "yargitay"]
