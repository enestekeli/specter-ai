from __future__ import annotations

import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from specter.source_registry import SOURCE_CONFIGS
from scripts.generate_kaysis_inventory_report import build_rows


OUT_PATH = ROOT / "docs" / "analysis" / "generated" / "kaysis_ve_kaysis_disi_kurumlar.md"

EXTERNAL_CORPORA = [
    {
        "source_key": "kms",
        "kurum_corpus": "KAYSIS / KMS",
        "tur": "Kaysis ici ana mevzuat corpus'u",
        "neden": "Ana kurum mevzuat omurgasi; kuruma degil dogrudan KMS sistemine bagli.",
    },
    {
        "source_key": "detsis",
        "kurum_corpus": "DETSIS / KAYSIS Discovery",
        "tur": "Kurum evreni ve discovery pipeline",
        "neden": "Kurum kaynak sistemidir; tekil kurum scraper'i degildir.",
    },
    {
        "source_key": "mevzuatgov",
        "kurum_corpus": "mevzuat.gov.tr",
        "tur": "Merkezi konsolide mevzuat corpus'u",
        "neden": "Kurum bazli degil; merkezi mevzuat corpus'u.",
    },
    {
        "source_key": "resmi_gazete",
        "kurum_corpus": "Resmi Gazete",
        "tur": "Gunluk mevzuat ve degisiklik corpus'u",
        "neden": "Kurum bazli degil; yayim corpus'u.",
    },
    {
        "source_key": "aihm",
        "kurum_corpus": "AIHM",
        "tur": "Uluslararasi yargi corpus'u",
        "neden": "Turkiye kamu kurum evreninin disinda.",
    },
    {
        "source_key": "istac",
        "kurum_corpus": "Istanbul Tahkim Merkezi",
        "tur": "Tahkim kararlari",
        "neden": "Kaysis mevzuat corpus'u disinda ayri hakem karari surface'i.",
    },
    {
        "source_key": "tff_tahkim",
        "kurum_corpus": "Turkiye Futbol Federasyonu Tahkim Kurulu",
        "tur": "Tahkim kararlari",
        "neden": "Kaysis disi spor tahkim corpus'u.",
    },
    {
        "source_key": "tbb_hakem_heyeti",
        "kurum_corpus": "Turkiye Bankalar Birligi Hakem Heyeti",
        "tur": "Acik belge / hakem heyeti corpus'u",
        "neden": "Kaysis disi sektor kurumu ve acik belge hatti.",
    },
    {
        "source_key": "sigorta_tahkim",
        "kurum_corpus": "Sigorta Tahkim Komisyonu",
        "tur": "Acik dergi / bulten / rapor corpus'u",
        "neden": "Kaysis disi tahkim corpus'u; bireysel kararlar auth-gated.",
    },
    {
        "source_key": "masak",
        "kurum_corpus": "Mali Suclari Arastirma Kurulu",
        "tur": "Duyuru / rehber / mevzuat corpus'u",
        "neden": "DETSIS master eslesmesi net gorunmuyor; ayri kurum source'u olarak izleniyor.",
    },
]


def render() -> str:
    rows, aggregate = build_rows()
    generated_at = datetime.now(timezone.utc).astimezone().isoformat()
    mevzuatli = [row for row in rows if row["mevzuat_var"]]
    by_category: dict[str, list[dict[str, object]]] = defaultdict(list)
    for row in mevzuatli:
        by_category[str(row["kategori"])].append(row)
    for category_rows in by_category.values():
        category_rows.sort(key=lambda row: (-int(row["mevzuat_row_count"]), str(row["kurum_adi"])))

    lines: list[str] = []
    lines.append("# KAYSIS ve KAYSIS Disi Tum Kurumlar")
    lines.append("")
    lines.append(f"Uretim zamani: `{generated_at}`")
    lines.append("")
    lines.append("Bu dosya iki evreni tek yerde toplar:")
    lines.append("- KAYSIS/KMS icinde mevzuati bulunan tum kurumlar")
    lines.append("- KAYSIS disinda ayri source olarak izlenen tum kurum veya corpus'lar")
    lines.append("")
    lines.append("## Ozet")
    lines.append("")
    lines.append("| Alan | Deger |")
    lines.append("|---|---:|")
    lines.append(f"| KAYSIS master toplam ana kurum | {aggregate['totals']['master_total']} |")
    lines.append(f"| KAYSIS mevzuatli kurum | {len(mevzuatli)} |")
    lines.append(f"| KAYSIS disi / ayri corpus sayisi | {len(EXTERNAL_CORPORA)} |")
    lines.append("")
    lines.append("## 1. KAYSIS Icindeki Mevzuatli Tum Kurumlar")
    lines.append("")
    lines.append("Asagidaki listede `config/detsis_mevzuat_durumu.json` icinde `mevzuat_var=true` olan tum kurumlar vardir.")
    lines.append("")
    for category in sorted(by_category, key=lambda item: (-len(by_category[item]), item)):
        category_rows = by_category[category]
        lines.append(f"### {category} ({len(category_rows)})")
        lines.append("")
        lines.append("| DETSIS No | Kurum | Statü | Mevzuat satiri | KAYSIS URL | Aktif source |")
        lines.append("|---:|---|---|---:|---|---|")
        for row in category_rows:
            source_keys = ", ".join(row["aktif_source_keys"]) or "-"
            lines.append(
                f"| {row['detsis_no']} | {row['kurum_adi']} | {row['statu']} | {row['mevzuat_row_count']} | {row['kaysis_url']} | {source_keys} |"
            )
        lines.append("")

    lines.append("## 2. KAYSIS Disindaki Tum Kurumlar / Corpus'lar")
    lines.append("")
    lines.append("Bu bolum, KAYSIS kurum mevzuat evreninden ayri izledigimiz aktif source'lari listeler.")
    lines.append("")
    lines.append("| Source key | Kurum / corpus | Tur | Readiness | Neden bu bolumde |")
    lines.append("|---|---|---|---|---|")
    for item in EXTERNAL_CORPORA:
        readiness = SOURCE_CONFIGS[item["source_key"]].readiness
        lines.append(
            f"| {item['source_key']} | {item['kurum_corpus']} | {item['tur']} | `{readiness}` | {item['neden']} |"
        )
    lines.append("")
    lines.append("## Not")
    lines.append("")
    lines.append("- Bu dosya kasitli olarak uzun tutuldu; amac tum kurum/corpus evrenini tek Markdown icinde vermek.")
    lines.append("- Daha makine-dostu tam dump icin `docs/analysis/generated/kaysis_kurum_envanteri.json` ve `...csv` dosyalarini kullan.")
    return "\n".join(lines) + "\n"


def main() -> None:
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(render(), encoding="utf-8")
    print(f"Wrote {OUT_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
