from __future__ import annotations

import csv
import json
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from specter.source_registry import SOURCE_CONFIGS

CONFIG_DIR = ROOT / "config"
OUT_DIR = ROOT / "docs" / "analysis" / "generated"
OUT_MD = OUT_DIR / "kaysis_kurum_envanteri.md"
OUT_JSON = OUT_DIR / "kaysis_kurum_envanteri.json"
OUT_CSV = OUT_DIR / "kaysis_kurum_envanteri.csv"

MASTER_PATH = CONFIG_DIR / "detsis_master_kurumlar.json"
MASTER_SUMMARY_PATH = CONFIG_DIR / "detsis_master_kurumlar_ozet.json"
STATUS_PATH = CONFIG_DIR / "detsis_mevzuat_durumu.json"
STATUS_SUMMARY_PATH = CONFIG_DIR / "detsis_mevzuat_ozet.json"
KURUMLAR_MEVZUATLI_PATH = CONFIG_DIR / "kurumlar_mevzuatli.json"


INSTITUTION_SOURCE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("anayasa mahkemesi", ("aym_norm", "aym_siyasi_parti", "aym_bireysel_emsal")),
    ("bankacilik duzenleme ve denetleme kurumu", ("bddk",)),
    ("enerji piyasasi duzenleme kurumu", ("epdk",)),
    ("hakimler ve savcilar kurulu", ("hsk",)),
    ("kamu ihale kurumu", ("kik",)),
    ("kisisel verileri koruma kurumu", ("kvkk",)),
    ("mali suclari arastirma kurulu", ("masak",)),
    ("kamu denetciligi kurumu", ("ombudsman",)),
    ("rekabet kurumu", ("rekabet", "rekabet_yargi")),
    ("radyo ve televizyon ust kurulu", ("rtuk",)),
    ("sayistay", ("sayistay",)),
    ("sermaye piyasasi kurulu", ("spk",)),
    ("sigorta tahkim komisyonu", ("sigorta_tahkim",)),
    ("turkiye buyuk millet meclisi", ("tbmm_acik_veri",)),
    ("turkiye bankalar birligi", ("tbb_hakem_heyeti",)),
    ("turkiye insan haklari ve esitlik kurumu", ("tihek",)),
    ("uyusmazlik mahkemesi", ("uyusmazlik",)),
    ("yuksek secim kurulu", ("ysk",)),
    ("danistay", ("danistay",)),
)


def normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.replace("ı", "i").replace("İ", "I")
    return " ".join(text.casefold().split())


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def infer_source_keys(unit_name: str) -> list[str]:
    normalized = normalize_text(unit_name)
    matched: list[str] = []
    for needle, source_keys in INSTITUTION_SOURCE_RULES:
        if needle in normalized:
            matched.extend(source_keys)
    return sorted(set(matched))


def source_readiness(source_keys: list[str]) -> list[str]:
    levels: list[str] = []
    for key in source_keys:
        config = SOURCE_CONFIGS.get(key)
        if config is not None:
            levels.append(f"{key}:{config.readiness}")
    return levels


def build_rows() -> tuple[list[dict[str, object]], dict[str, object]]:
    master = load_json(MASTER_PATH)
    master_summary = load_json(MASTER_SUMMARY_PATH)
    status = load_json(STATUS_PATH)
    status_summary = load_json(STATUS_SUMMARY_PATH)
    mevzuatli = load_json(KURUMLAR_MEVZUATLI_PATH)
    mevzuatli_ids = {str(item["kaysis_id"]) for item in mevzuatli}

    rows: list[dict[str, object]] = []
    category_counter: Counter[str] = Counter()
    status_counter: Counter[str] = Counter()
    source_counter: Counter[str] = Counter()
    uncovered_mevzuatli = 0

    for detsis_no, unit in sorted(master.items(), key=lambda item: (item[1].get("kategoriAdi", ""), item[1].get("birimAdi", ""))):
        state = status.get(detsis_no, {})
        source_keys = infer_source_keys(unit.get("birimAdi", ""))
        if state.get("mevzuat_var") and not source_keys:
            uncovered_mevzuatli += 1

        category = unit.get("kategoriAdi", "")
        unit_status = unit.get("statuAdi", "")
        category_counter[category] += 1
        status_counter[unit_status] += 1
        for source_key in source_keys:
            source_counter[source_key] += 1

        row = {
            "detsis_no": int(detsis_no),
            "kurum_adi": unit.get("birimAdi"),
            "kategori": category,
            "statu": unit_status,
            "kurum_hiyerarsisi": unit.get("kurumHiyerarsisi"),
            "source_presets": unit.get("source_presets", []),
            "kaysis_url": state.get("kaysis_url"),
            "mevzuat_var": bool(state.get("mevzuat_var")),
            "mevzuat_table_count": int(state.get("mevzuat_table_count") or 0),
            "mevzuat_row_count": int(state.get("mevzuat_row_count") or 0),
            "http_status": state.get("http_status"),
            "kurumlar_mevzuatli_listesinde": str(detsis_no) in mevzuatli_ids,
            "aktif_source_keys": source_keys,
            "aktif_source_readiness": source_readiness(source_keys),
        }
        rows.append(row)

    top_mevzuatli = sorted(
        (row for row in rows if row["mevzuat_var"]),
        key=lambda row: (-int(row["mevzuat_row_count"]), str(row["kurum_adi"])),
    )[:25]

    dedicated_units = [row for row in rows if row["aktif_source_keys"]]
    unmapped_categories = defaultdict(int)
    for row in rows:
        if not row["aktif_source_keys"]:
            unmapped_categories[str(row["kategori"])] += 1

    aggregate = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(),
        "source_files": {
            "master": str(MASTER_PATH.relative_to(ROOT)),
            "master_summary": str(MASTER_SUMMARY_PATH.relative_to(ROOT)),
            "status": str(STATUS_PATH.relative_to(ROOT)),
            "status_summary": str(STATUS_SUMMARY_PATH.relative_to(ROOT)),
            "kurumlar_mevzuatli": str(KURUMLAR_MEVZUATLI_PATH.relative_to(ROOT)),
        },
        "official_totals": master_summary.get("official_totals", {}),
        "totals": {
            "master_total": len(rows),
            "mevzuatli_kurum": status_summary.get("mevzuatli_kurum"),
            "mevzuatsiz_kurum": status_summary.get("mevzuatsiz_kurum"),
            "hata": status_summary.get("hata"),
            "toplam_mevzuat_satiri": status_summary.get("toplam_mevzuat_satiri"),
            "dedicated_source_match_count": len(dedicated_units),
            "dedicated_source_unique_keys": sorted(source_counter.keys()),
            "uncovered_mevzuatli_kurum": uncovered_mevzuatli,
        },
        "category_counts": dict(category_counter.most_common()),
        "status_counts": dict(status_counter.most_common()),
        "preset_summary": status_summary.get("preset_summary", {}),
        "source_match_counts": dict(source_counter.most_common()),
        "top_mevzuatli_kurumlar": top_mevzuatli,
        "unmapped_category_counts": dict(sorted(unmapped_categories.items(), key=lambda item: (-item[1], item[0]))),
    }
    return rows, aggregate


def write_json(rows: list[dict[str, object]], aggregate: dict[str, object]) -> None:
    payload = {
        "aggregate": aggregate,
        "rows": rows,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(rows: list[dict[str, object]]) -> None:
    fieldnames = [
        "detsis_no",
        "kurum_adi",
        "kategori",
        "statu",
        "kurum_hiyerarsisi",
        "source_presets",
        "kaysis_url",
        "mevzuat_var",
        "mevzuat_table_count",
        "mevzuat_row_count",
        "http_status",
        "kurumlar_mevzuatli_listesinde",
        "aktif_source_keys",
        "aktif_source_readiness",
    ]
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            serialized = dict(row)
            serialized["source_presets"] = ", ".join(row["source_presets"])
            serialized["aktif_source_keys"] = ", ".join(row["aktif_source_keys"])
            serialized["aktif_source_readiness"] = ", ".join(row["aktif_source_readiness"])
            writer.writerow(serialized)


def render_markdown(rows: list[dict[str, object]], aggregate: dict[str, object]) -> str:
    totals = aggregate["totals"]
    official = aggregate["official_totals"]
    lines: list[str] = []
    lines.append("# KAYSIS / DETSIS Kurum Envanteri")
    lines.append("")
    lines.append(f"Uretim zamani: `{aggregate['generated_at']}`")
    lines.append("")
    lines.append("Bu rapor su dosyalardan uretildi:")
    lines.append(f"- `{aggregate['source_files']['master']}`")
    lines.append(f"- `{aggregate['source_files']['status']}`")
    lines.append(f"- `{aggregate['source_files']['master_summary']}`")
    lines.append(f"- `{aggregate['source_files']['status_summary']}`")
    lines.append(f"- `{aggregate['source_files']['kurumlar_mevzuatli']}`")
    lines.append("")
    lines.append("## Ozet")
    lines.append("")
    lines.append("| Alan | Deger |")
    lines.append("|---|---:|")
    lines.append(f"| Resmi toplam birim sayisi | {official.get('toplamBirimSayisi', 0)} |")
    lines.append(f"| Resmi toplam ana kurum sayisi | {official.get('toplamAnaKurumBirimSayisi', 0)} |")
    lines.append(f"| Master kurum sayisi | {totals['master_total']} |")
    lines.append(f"| Mevzuatli kurum | {totals['mevzuatli_kurum']} |")
    lines.append(f"| Mevzuatsiz kurum | {totals['mevzuatsiz_kurum']} |")
    lines.append(f"| Toplam mevzuat satiri | {totals['toplam_mevzuat_satiri']} |")
    lines.append(f"| Dedike source ile eslesen kurum | {totals['dedicated_source_match_count']} |")
    lines.append(f"| Dedike source eslesmeyen ama mevzuatli kurum | {totals['uncovered_mevzuatli_kurum']} |")
    lines.append("")
    lines.append("## Kategori Dagilimi")
    lines.append("")
    lines.append("| Kategori | Kurum sayisi |")
    lines.append("|---|---:|")
    for name, count in aggregate["category_counts"].items():
        lines.append(f"| {name} | {count} |")
    lines.append("")
    lines.append("## Preset / Mevzuat Ozeti")
    lines.append("")
    lines.append("| Preset | Kurum | Mevzuatli | Mevzuatsiz | Toplam mevzuat satiri |")
    lines.append("|---|---:|---:|---:|---:|")
    for preset, summary in aggregate["preset_summary"].items():
        lines.append(
            f"| {preset} | {summary['kurum_total']} | {summary['mevzuatli_kurum']} | {summary['mevzuatsiz_kurum']} | {summary['toplam_mevzuat_satiri']} |"
        )
    lines.append("")
    lines.append("## Aktif Source Eslestirmeleri")
    lines.append("")
    lines.append("| Source key | Eslesen kurum sayisi | Readiness |")
    lines.append("|---|---:|---|")
    for source_key, count in aggregate["source_match_counts"].items():
        readiness = SOURCE_CONFIGS[source_key].readiness
        lines.append(f"| {source_key} | {count} | `{readiness}` |")
    lines.append("")
    lines.append("## En Cok Mevzuat Kaydi Olan Ilk 25 Kurum")
    lines.append("")
    lines.append("| DETSIS No | Kurum | Kategori | Mevzuat satiri | Aktif source |")
    lines.append("|---:|---|---|---:|---|")
    for row in aggregate["top_mevzuatli_kurumlar"]:
        source_keys = ", ".join(row["aktif_source_keys"]) or "-"
        lines.append(
            f"| {row['detsis_no']} | {row['kurum_adi']} | {row['kategori']} | {row['mevzuat_row_count']} | {source_keys} |"
        )
    lines.append("")
    lines.append("## Dedike Source Ile Eslestirilen Kurumlar")
    lines.append("")
    lines.append("| DETSIS No | Kurum | Kategori | Mevzuat | Source key'ler |")
    lines.append("|---:|---|---|---:|---|")
    for row in [item for item in rows if item["aktif_source_keys"]]:
        lines.append(
            f"| {row['detsis_no']} | {row['kurum_adi']} | {row['kategori']} | {row['mevzuat_row_count']} | {', '.join(row['aktif_source_keys'])} |"
        )
    lines.append("")
    lines.append("## Tam Dump Dosyalari")
    lines.append("")
    lines.append(f"- JSON: `{OUT_JSON.relative_to(ROOT)}`")
    lines.append(f"- CSV: `{OUT_CSV.relative_to(ROOT)}`")
    lines.append("")
    lines.append("CSV ve JSON icinde tum kurumlar icin su alanlar bulunur:")
    lines.append("- `detsis_no`")
    lines.append("- `kurum_adi`")
    lines.append("- `kategori`")
    lines.append("- `statu`")
    lines.append("- `kurum_hiyerarsisi`")
    lines.append("- `source_presets`")
    lines.append("- `kaysis_url`")
    lines.append("- `mevzuat_var`")
    lines.append("- `mevzuat_table_count`")
    lines.append("- `mevzuat_row_count`")
    lines.append("- `http_status`")
    lines.append("- `kurumlar_mevzuatli_listesinde`")
    lines.append("- `aktif_source_keys`")
    lines.append("- `aktif_source_readiness`")
    lines.append("")
    lines.append("## Notlar")
    lines.append("")
    lines.append("- Bu rapor KAYSIS/KMS hedef evrenini `DETSIS + mevzuat durumu` uzerinden yazar; kurum eslestirmeleri source bazli heuristic kurallarla uretilir.")
    lines.append("- `Dedike source` eslesmesi olmayan kurumlar yine KMS icinde mevzuat sahibi olabilir; bu sadece ayri karar/source adapter'imiz olmadigini gosterir.")
    lines.append("- `tbb_hakem_heyeti`, `sigorta_tahkim`, `istac`, `tff_tahkim` gibi bazi source'lar DETSIS kurum evreninde bire bir yer almayabilir veya dolayli eslesebilir.")
    return "\n".join(lines) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows, aggregate = build_rows()
    write_json(rows, aggregate)
    write_csv(rows)
    OUT_MD.write_text(render_markdown(rows, aggregate), encoding="utf-8")
    print(f"Wrote {OUT_MD.relative_to(ROOT)}")
    print(f"Wrote {OUT_JSON.relative_to(ROOT)}")
    print(f"Wrote {OUT_CSV.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
