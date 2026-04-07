from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import run_source


def test_build_command_for_kms_supports_dry_run_and_limit():
    command = run_source.build_command("kms", dry_run=True, limit=3, passthrough=["--workers", "1"])

    assert command[0] == sys.executable
    assert command[1].endswith(str(Path("sources") / "kms" / "mevzuat_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "3", "--workers", "1"]


def test_build_command_renamed_aym_source_uses_new_path():
    command = run_source.build_command("aym_norm", limit=5)

    assert command[1].endswith(str(Path("sources") / "aym" / "aym_norm_downloader.py"))
    assert command[2:] == ["--limit", "5"]


def test_build_command_for_detsis_uses_canonical_source_path():
    command = run_source.build_command("detsis", passthrough=["run-all", "--workers", "2"])

    assert command[1].endswith(str(Path("sources") / "detsis" / "detsis_kaysis_pipeline.py"))
    assert command[2:] == ["run-all", "--workers", "2"]


def test_build_command_for_detsis_defaults_to_run_all():
    command = run_source.build_command("detsis")

    assert command[2:] == ["run-all"]


def test_build_command_for_rekabet_supports_dry_run_and_limit():
    command = run_source.build_command("rekabet", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "rekabet" / "rekabet_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_kvkk_supports_dry_run_and_limit():
    command = run_source.build_command("kvkk", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "kvkk" / "kvkk_karar_ozetleri_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_rejects_unsupported_dry_run():
    with pytest.raises(ValueError, match="does not support --dry-run"):
        run_source.build_command("aihm", dry_run=True)


def test_build_command_rejects_unsupported_limit():
    with pytest.raises(ValueError, match="does not support --limit"):
        run_source.build_command("mevzuatgov", limit=1)


def test_root_dir_resolves_to_repo_root():
    assert (run_source.ROOT_DIR / "run_source.py").exists()
