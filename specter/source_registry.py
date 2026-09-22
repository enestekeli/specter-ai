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
    doc_type: str = "karar"  # "karar" | "mevzuat"
    default_passthrough: tuple[str, ...] = ()
    readiness: str = "validated"


SOURCE_CONFIGS: dict[str, SourceConfig] = {
    "kms": SourceConfig(
        key="kms",
        script_path=ROOT_DIR / "sources" / "kms" / "mevzuat_downloader.py",
        output_subdir="mevzuatlar/kms_mevzuat",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="mevzuat",
        readiness="implemented",
    ),
    "aihm": SourceConfig(
        key="aihm",
        script_path=ROOT_DIR / "sources" / "aihm" / "aihm_downloader.py",
        output_subdir="kararlar/aihm_turkiye",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="karar",
    ),
    "aym_norm": SourceConfig(
        key="aym_norm",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_norm_downloader.py",
        output_subdir="kararlar/aym_norm",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="karar",
    ),
    "aym_siyasi_parti": SourceConfig(
        key="aym_siyasi_parti",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_siyasi_parti_downloader.py",
        output_subdir="kararlar/aym_siyasi_parti",
        supports_dry_run=False,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="karar",
    ),
    "aym_bireysel_emsal": SourceConfig(
        key="aym_bireysel_emsal",
        script_path=ROOT_DIR / "sources" / "aym" / "aym_bireysel_emsal_downloader.py",
        output_subdir="kararlar/aym_bireysel_emsal",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
    ),
    "detsis": SourceConfig(
        key="detsis",
        script_path=ROOT_DIR / "sources" / "detsis" / "detsis_kaysis_pipeline.py",
        output_subdir="mevzuatlar/detsis_kurum_envanteri",
        supports_dry_run=False,
        supports_limit=False,
        timeout_seconds=2400,
        doc_type="mevzuat",
        default_passthrough=("run-all",),
    ),
    "rekabet": SourceConfig(
        key="rekabet",
        script_path=ROOT_DIR / "sources" / "rekabet" / "rekabet_kararlari_downloader.py",
        output_subdir="kararlar/rekabet_kurumu",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="karar",
        readiness="implemented",
    ),
    "rekabet_yargi": SourceConfig(
        key="rekabet_yargi",
        script_path=ROOT_DIR / "sources" / "rekabet" / "rekabet_yargi_kararlari_downloader.py",
        output_subdir="kararlar/rekabet_yargi",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
    ),
    "kvkk": SourceConfig(
        key="kvkk",
        script_path=ROOT_DIR / "sources" / "kvkk" / "kvkk_karar_ozetleri_downloader.py",
        output_subdir="kararlar/kvkk_kurul",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=1800,
        doc_type="karar",
        readiness="implemented",
    ),
    "kik": SourceConfig(
        key="kik",
        script_path=ROOT_DIR / "sources" / "kik" / "kik_kurul_kararlari_downloader.py",
        output_subdir="kararlar/kik_kurul",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=2400,
        doc_type="karar",
        readiness="implemented",
    ),
    "spk": SourceConfig(
        key="spk",
        script_path=ROOT_DIR / "sources" / "spk" / "spk_bulten_downloader.py",
        output_subdir="kararlar/spk_bulten",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
    ),
    "mevzuatgov": SourceConfig(
        key="mevzuatgov",
        script_path=ROOT_DIR / "sources" / "mevzuatgov" / "mevzuatgov.py",
        output_subdir="mevzuatlar/mevzuatgov",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=2400,
        doc_type="mevzuat",
    ),
    "tihek": SourceConfig(
        key="tihek",
        script_path=ROOT_DIR / "sources" / "tihek" / "tihek_kurul_kararlari_downloader.py",
        output_subdir="kararlar/tihek_kurul",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
        readiness="implemented",
    ),
    "ombudsman": SourceConfig(
        key="ombudsman",
        script_path=ROOT_DIR / "sources" / "ombudsman" / "ombudsman_kararlari_downloader.py",
        output_subdir="kararlar/ombudsman",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "epdk": SourceConfig(
        key="epdk",
        script_path=ROOT_DIR / "sources" / "epdk" / "epdk_kurul_kararlari_downloader.py",
        output_subdir="kararlar/epdk_kurul",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "bddk": SourceConfig(
        key="bddk",
        script_path=ROOT_DIR / "sources" / "bddk" / "bddk_mevzuat_downloader.py",
        output_subdir="mevzuatlar/bddk_mevzuat",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="mevzuat",
        readiness="implemented",
    ),
    "hsk": SourceConfig(
        key="hsk",
        script_path=ROOT_DIR / "sources" / "hsk" / "hsk_kararlari_downloader.py",
        output_subdir="kararlar/hsk",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
    ),
    "masak": SourceConfig(
        key="masak",
        script_path=ROOT_DIR / "sources" / "masak" / "masak_duyuru_downloader.py",
        output_subdir="kararlar/masak_duyuru",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
    ),
    "rtuk": SourceConfig(
        key="rtuk",
        script_path=ROOT_DIR / "sources" / "rtuk" / "rtuk_kararlari_downloader.py",
        output_subdir="kararlar/rtuk",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=3600,
        doc_type="karar",
        readiness="implemented",
    ),
    "uyusmazlik": SourceConfig(
        key="uyusmazlik",
        script_path=ROOT_DIR / "sources" / "uyusmazlik" / "uyusmazlik_kararlari_downloader.py",
        output_subdir="kararlar/uyusmazlik_mahkemesi",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "ysk": SourceConfig(
        key="ysk",
        script_path=ROOT_DIR / "sources" / "ysk" / "ysk_kararlari_downloader.py",
        output_subdir="kararlar/ysk",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "sayistay": SourceConfig(
        key="sayistay",
        script_path=ROOT_DIR / "sources" / "sayistay" / "sayistay_kararlari_downloader.py",
        output_subdir="kararlar/sayistay",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "sigorta_tahkim": SourceConfig(
        key="sigorta_tahkim",
        script_path=ROOT_DIR / "sources" / "sigorta_tahkim" / "sigorta_tahkim_kararlari_downloader.py",
        output_subdir="kararlar/sigorta_tahkim",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "tbb_hakem_heyeti": SourceConfig(
        key="tbb_hakem_heyeti",
        script_path=ROOT_DIR / "sources" / "tbb_hakem_heyeti" / "tbb_hakem_heyeti_downloader.py",
        output_subdir="kararlar/tbb_hakem_heyeti",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "resmi_gazete": SourceConfig(
        key="resmi_gazete",
        script_path=ROOT_DIR / "sources" / "resmi_gazete" / "resmi_gazete_arsiv_downloader.py",
        output_subdir="mevzuatlar/resmi_gazete",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="mevzuat",
    ),
    "tbmm_acik_veri": SourceConfig(
        key="tbmm_acik_veri",
        script_path=ROOT_DIR / "sources" / "tbmm_acik_veri" / "tbmm_acik_veri_downloader.py",
        output_subdir="mevzuatlar/tbmm_acik_veri",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="mevzuat",
    ),
    "istac": SourceConfig(
        key="istac",
        script_path=ROOT_DIR / "sources" / "istac" / "istac_hakem_kararlari_downloader.py",
        output_subdir="kararlar/istac",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "tff_tahkim": SourceConfig(
        key="tff_tahkim",
        script_path=ROOT_DIR / "sources" / "tff_tahkim" / "tff_tahkim_kararlari_downloader.py",
        output_subdir="kararlar/tff_tahkim",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=7200,
        doc_type="karar",
    ),
    "danistay": SourceConfig(
        key="danistay",
        script_path=ROOT_DIR / "sources" / "danistay" / "danistay_downloader.py",
        output_subdir="kararlar/danistay",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=43200,
        doc_type="karar",
        readiness="implemented",
    ),
    "yargitay": SourceConfig(
        key="yargitay",
        script_path=ROOT_DIR / "sources" / "yargitay" / "yargitay_downloader.py",
        output_subdir="kararlar/yargitay",
        supports_dry_run=True,
        supports_limit=True,
        timeout_seconds=43200,
        doc_type="karar",
        readiness="implemented",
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
