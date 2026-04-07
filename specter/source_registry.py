from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class SourceConfig:
    key: str
    script_path: Path
    output_subdir: str
    supports_dry_run: bool
    supports_limit: bool
    timeout_seconds: int
    default_passthrough: tuple[str, ...] = ()


SOURCE_CONFIGS: dict[str, SourceConfig] = {
    "kms": SourceConfig(
        key="kms",
        script_path=ROOT_DIR / "sources" / "kms" / "mevzuat_downloader.py",
        output_subdir="mevzuat",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "aihm": SourceConfig(
        key="aihm",
        script_path=ROOT_DIR / "sources" / "aihm" / "aihm_downloader.py",
        output_subdir="aihm_turkiye_kararlari",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "aym_norm": SourceConfig(
        key="aym_norm",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_norm_downloader.py",
        output_subdir="aym_norm_kararlar",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "aym_siyasi_parti": SourceConfig(
        key="aym_siyasi_parti",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_siyasi_parti_downloader.py",
        output_subdir="aym_siyasi_parti_kararlari",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "detsis": SourceConfig(
        key="detsis",
        script_path=ROOT_DIR / "sources" / "detsis" / "detsis_kaysis_pipeline.py",
        output_subdir="detsis_kaysis",
        supports_dry_run=False,
        supports_limit=False,
        timeout_seconds=2400,
        default_passthrough=("run-all",),
    ),
    "rekabet": SourceConfig(
        key="rekabet",
        script_path=ROOT_DIR / "sources" / "rekabet" / "rekabet_kararlari_downloader.py",
        output_subdir="rekabet_kurumu_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "kvkk": SourceConfig(
        key="kvkk",
        script_path=ROOT_DIR / "sources" / "kvkk" / "kvkk_karar_ozetleri_downloader.py",
        output_subdir="kvkk_kurul_karar_ozetleri",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
    ),
    "kik": SourceConfig(
        key="kik",
        script_path=ROOT_DIR / "sources" / "kik" / "kik_kurul_kararlari_downloader.py",
        output_subdir="kik_kurul_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=2400,
    ),
    "spk": SourceConfig(
        key="spk",
        script_path=ROOT_DIR / "sources" / "spk" / "spk_bulten_downloader.py",
        output_subdir="spk_bultenleri",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
    ),
    "mevzuatgov": SourceConfig(
        key="mevzuatgov",
        script_path=ROOT_DIR / "sources" / "mevzuatgov" / "mevzuatgov.py",
        output_subdir="mevzuatgov",
        supports_dry_run=True,
        supports_limit=False,
        timeout_seconds=2400,
    ),
    "tihek": SourceConfig(
        key="tihek",
        script_path=ROOT_DIR / "sources" / "tihek" / "tihek_kurul_kararlari_downloader.py",
        output_subdir="tihek_kurul_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
    ),
    "ombudsman": SourceConfig(
        key="ombudsman",
        script_path=ROOT_DIR / "sources" / "ombudsman" / "ombudsman_kararlari_downloader.py",
        output_subdir="ombudsman_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "epdk": SourceConfig(
        key="epdk",
        script_path=ROOT_DIR / "sources" / "epdk" / "epdk_kurul_kararlari_downloader.py",
        output_subdir="epdk_kurul_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "bddk": SourceConfig(
        key="bddk",
        script_path=ROOT_DIR / "sources" / "bddk" / "bddk_mevzuat_downloader.py",
        output_subdir="bddk_mevzuat",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
    ),
}


def get_source_config(source: str) -> SourceConfig:
    try:
        return SOURCE_CONFIGS[source]
    except KeyError as exc:
        raise ValueError(f"Unknown source: {source}") from exc


def source_keys() -> list[str]:
    return sorted(SOURCE_CONFIGS.keys())
