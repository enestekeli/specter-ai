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


def test_build_command_for_aym_bireysel_emsal_supports_dry_run_and_limit():
    command = run_source.build_command("aym_bireysel_emsal", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "aym" / "aym_bireysel_emsal_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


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


def test_build_command_for_rekabet_yargi_supports_dry_run_and_limit():
    command = run_source.build_command("rekabet_yargi", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "rekabet" / "rekabet_yargi_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_kvkk_supports_dry_run_and_limit():
    command = run_source.build_command("kvkk", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "kvkk" / "kvkk_karar_ozetleri_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_kik_supports_dry_run_and_limit():
    command = run_source.build_command("kik", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "kik" / "kik_kurul_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_hsk_supports_dry_run_and_limit():
    command = run_source.build_command("hsk", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "hsk" / "hsk_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_masak_supports_dry_run_and_limit():
    command = run_source.build_command("masak", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "masak" / "masak_duyuru_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_rtuk_supports_dry_run_and_limit():
    command = run_source.build_command("rtuk", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "rtuk" / "rtuk_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_uyusmazlik_supports_dry_run_and_limit():
    command = run_source.build_command("uyusmazlik", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "uyusmazlik" / "uyusmazlik_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_ysk_supports_dry_run_and_limit():
    command = run_source.build_command("ysk", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "ysk" / "ysk_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_sayistay_supports_dry_run_and_limit():
    command = run_source.build_command("sayistay", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "sayistay" / "sayistay_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_sigorta_tahkim_supports_dry_run_and_limit():
    command = run_source.build_command("sigorta_tahkim", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "sigorta_tahkim" / "sigorta_tahkim_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_tbb_hakem_heyeti_supports_dry_run_and_limit():
    command = run_source.build_command("tbb_hakem_heyeti", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "tbb_hakem_heyeti" / "tbb_hakem_heyeti_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_resmi_gazete_supports_dry_run_and_limit():
    command = run_source.build_command("resmi_gazete", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "resmi_gazete" / "resmi_gazete_arsiv_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_tbmm_acik_veri_supports_dry_run_and_limit():
    command = run_source.build_command("tbmm_acik_veri", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "tbmm_acik_veri" / "tbmm_acik_veri_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_istac_supports_dry_run_and_limit():
    command = run_source.build_command("istac", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "istac" / "istac_hakem_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_tff_tahkim_supports_dry_run_and_limit():
    command = run_source.build_command("tff_tahkim", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "tff_tahkim" / "tff_tahkim_kararlari_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_danistay_supports_dry_run_and_limit():
    command = run_source.build_command("danistay", dry_run=True, limit=2, passthrough=["--workers", "1"])

    assert command[1].endswith(str(Path("sources") / "danistay" / "danistay_downloader.py"))
    assert command[2:] == ["--dry-run", "--limit", "2", "--workers", "1"]


def test_build_command_for_mevzuatgov_supports_dry_run_and_limit():
    command = run_source.build_command("mevzuatgov", dry_run=True, limit=2)

    assert command[1].endswith(str(Path("sources") / "mevzuatgov" / "mevzuatgov.py"))
    assert command[2:] == ["--dry-run", "--limit", "2"]


def test_build_command_rejects_unsupported_dry_run():
    with pytest.raises(ValueError, match="does not support --dry-run"):
        run_source.build_command("aihm", dry_run=True)


def test_build_command_rejects_unsupported_limit():
    with pytest.raises(ValueError, match="does not support --limit"):
        run_source.build_command("detsis", limit=1)


def test_root_dir_resolves_to_repo_root():
    assert (run_source.ROOT_DIR / "run_source.py").exists()
