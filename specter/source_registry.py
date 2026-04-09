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
    readiness: str = "validated"


SOURCE_CONFIGS: dict[str, SourceConfig] = {
    "kms": SourceConfig(
        key="kms",
        script_path=ROOT_DIR / "sources" / "kms" / "mevzuat_downloader.py",
        output_subdir="mevzuat",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
        readiness="implemented",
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
    "aym_bireysel_emsal": SourceConfig(
        key="aym_bireysel_emsal",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_bireysel_emsal_downloader.py",
        output_subdir="aym_bireysel_emsal_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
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
        readiness="implemented",
    ),
    "kvkk": SourceConfig(
        key="kvkk",
        script_path=ROOT_DIR / "sources" / "kvkk" / "kvkk_karar_ozetleri_downloader.py",
        output_subdir="kvkk_kurul_karar_ozetleri",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
        readiness="implemented",
    ),
    "kik": SourceConfig(
        key="kik",
        script_path=ROOT_DIR / "sources" / "kik" / "kik_kurul_kararlari_downloader.py",
        output_subdir="kik_kurul_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=2400,
        readiness="implemented",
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
        readiness="implemented",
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
        readiness="implemented",
    ),
    "hsk": SourceConfig(
        key="hsk",
        script_path=ROOT_DIR / "sources" / "hsk" / "hsk_kararlari_downloader.py",
        output_subdir="hsk_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
    ),
    "masak": SourceConfig(
        key="masak",
        script_path=ROOT_DIR / "sources" / "masak" / "masak_duyuru_downloader.py",
        output_subdir="masak_duyurulari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
    ),
    "rtuk": SourceConfig(
        key="rtuk",
        script_path=ROOT_DIR / "sources" / "rtuk" / "rtuk_kararlari_downloader.py",
        output_subdir="rtuk_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        readiness="implemented",
    ),
    "uyusmazlik": SourceConfig(
        key="uyusmazlik",
        script_path=ROOT_DIR / "sources" / "uyusmazlik" / "uyusmazlik_kararlari_downloader.py",
        output_subdir="uyusmazlik_mahkemesi_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "ysk": SourceConfig(
        key="ysk",
        script_path=ROOT_DIR / "sources" / "ysk" / "ysk_kararlari_downloader.py",
        output_subdir="ysk_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "sayistay": SourceConfig(
        key="sayistay",
        script_path=ROOT_DIR / "sources" / "sayistay" / "sayistay_kararlari_downloader.py",
        output_subdir="sayistay_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "sigorta_tahkim": SourceConfig(
        key="sigorta_tahkim",
        script_path=ROOT_DIR / "sources" / "sigorta_tahkim" / "sigorta_tahkim_kararlari_downloader.py",
        output_subdir="sigorta_tahkim_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "tbb_hakem_heyeti": SourceConfig(
        key="tbb_hakem_heyeti",
        script_path=ROOT_DIR / "sources" / "tbb_hakem_heyeti" / "tbb_hakem_heyeti_downloader.py",
        output_subdir="tbb_hakem_heyeti",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "resmi_gazete": SourceConfig(
        key="resmi_gazete",
        script_path=ROOT_DIR / "sources" / "resmi_gazete" / "resmi_gazete_arsiv_downloader.py",
        output_subdir="resmi_gazete_arsivi",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "tbmm_acik_veri": SourceConfig(
        key="tbmm_acik_veri",
        script_path=ROOT_DIR / "sources" / "tbmm_acik_veri" / "tbmm_acik_veri_downloader.py",
        output_subdir="tbmm_acik_veri",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "istac": SourceConfig(
        key="istac",
        script_path=ROOT_DIR / "sources" / "istac" / "istac_hakem_kararlari_downloader.py",
        output_subdir="istac_hakem_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "tff_tahkim": SourceConfig(
        key="tff_tahkim",
        script_path=ROOT_DIR / "sources" / "tff_tahkim" / "tff_tahkim_kararlari_downloader.py",
        output_subdir="tff_tahkim_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
    ),
    "danistay": SourceConfig(
        key="danistay",
        script_path=ROOT_DIR / "sources" / "danistay" / "danistay_kararlari_downloader.py",
        output_subdir="danistay_kararlari",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=43200,
    ),
}


def get_source_config(source: str) -> SourceConfig:
    try:
        return SOURCE_CONFIGS[source]
    except KeyError as exc:
        raise ValueError(f"Unknown source: {source}") from exc


def source_keys() -> list[str]:
    return sorted(SOURCE_CONFIGS.keys())


def readiness_levels() -> list[str]:
    return sorted({config.readiness for config in SOURCE_CONFIGS.values()})


def source_keys_by_readiness(readiness: str) -> list[str]:
    if readiness not in readiness_levels():
        raise ValueError(f"Unknown readiness: {readiness}")
    return sorted(config.key for config in SOURCE_CONFIGS.values() if config.readiness == readiness)
