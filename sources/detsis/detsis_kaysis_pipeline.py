#!/usr/bin/env python3
"""
DETSIS + KAYSIS unified pipeline.

Yetkiler:
  - master kurum listesini toplar
  - kurum bazli mevzuat ozetini cikarir
  - mevzuatlari indirir

Ana komutlar:
  - collect-master
  - summarize-mevzuat
  - download
  - run-all
"""

from __future__ import annotations

import argparse
import json
import random
import re
import threading
import time
import unicodedata
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import sys

import requests
from bs4 import BeautifulSoup
ROOT_IMPORT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_IMPORT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_IMPORT_DIR))

from specter.core import (
    atomic_write_bytes as core_atomic_write_bytes,
    atomic_write_json as core_atomic_write_json,
    build_manifest_index,
    build_session as core_build_session,
    ensure_jsonl_artifact,
    get_thread_session as core_get_thread_session,
    request_with_retry as core_request_with_retry,
    write_json_artifact,
    write_run_summary,
)


ROOT_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = ROOT_DIR / "config"
EDEVLET_FILE = CONFIG_DIR / "edevlet_kurumlar.json"
RAW_DIR = ROOT_DIR / "data" / "raw" / "detsis_kaysis"

BASE = "https://yetkiliapi.detsis.gov.tr/api/backoffice/unauthorizedaccessdata"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Version": "v1",
    "Referer": "https://detsis.gov.tr/",
    "Origin": "https://detsis.gov.tr",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}

MASTER_OUT = CONFIG_DIR / "detsis_master_kurumlar.json"
MASTER_SUMMARY_OUT = CONFIG_DIR / "detsis_master_kurumlar_ozet.json"
MEVZUAT_DETAIL_OUT = CONFIG_DIR / "detsis_mevzuat_durumu.json"
MEVZUAT_SUMMARY_OUT = CONFIG_DIR / "detsis_mevzuat_ozet.json"
MEVZUAT_PROGRESS_OUT = CONFIG_DIR / ".detsis_mevzuat_progress.json"
DOWNLOAD_SUMMARY_OUT = CONFIG_DIR / "detsis_download_ozet.json"

KAYSIS_KURUM_URL = "https://kms.kaysis.gov.tr/Home/Kurum/{id}"
KAYSIS_GOSTER_URL = "https://kms.kaysis.gov.tr/Home/Goster/{id}"
TABLE_CLASSES = {"table", "table-striped", "table-hover"}
DEFAULT_WORKERS = 10
HTTP_MAX_RETRIES = 5
HTTP_BACKOFF_BASE = 1.0
HTTP_RETRY_STATUSES = {429, 500, 502, 503, 504}
SUMMARY_SAVE_EVERY = 25

PRESETS = {
    "cumhurbaskanligi": {
        "title": "DETSIS CUMHURBASKANLIGI COLLECTOR",
        "slug": "cumhurbaskanligi",
        "kategori_id": 17,
        "statu_ids": [313],
        "edevlet_mode": None,
    },
    "tbmm_baskanligi": {
        "title": "DETSIS TBMM BASKANLIGI COLLECTOR",
        "slug": "tbmm_baskanligi",
        "kategori_id": 16,
        "statu_ids": [201],
        "edevlet_mode": None,
    },
    "belediye_all": {
        "title": "DETSIS BELEDIYE ALL COLLECTOR",
        "slug": "belediyeler_all",
        "kategori_id": 204,
        "statu_ids": [74],
        "ozellikli_tur_ids": [299, 300, 301, 302],
        "edevlet_mode": None,
    },
    "yuksekogretim_kurulu": {
        "title": "DETSIS YUKSEKOGRETIM KURULU COLLECTOR",
        "slug": "yuksekogretim_kurulu",
        "kategori_id": 210,
        "statu_ids": [44],
        "name_contains": "Yükseköğretim Kurulu Başkanlığı",
        "edevlet_mode": None,
    },
    "yuksekogretim_kurumu_all": {
        "title": "DETSIS YUKSEKOGRETIM KURUMU ALL COLLECTOR",
        "slug": "yuksekogretim_kurumlari_all",
        "kategori_id": 132,
        "statu_ids": [44, 48, 72],
        "edevlet_mode": None,
    },
    "yuksek_yargi_kurulusu": {
        "title": "DETSIS YUKSEK YARGI KURULUSU COLLECTOR",
        "slug": "yuksek_yargi_kuruluslari",
        "kategori_id": 125,
        "statu_ids": [44],
        "edevlet_mode": None,
    },
    "bakanlik": {
        "title": "DETSIS BAKANLIK COLLECTOR",
        "slug": "bakanliklar",
        "kategori_id": 19,
        "statu_ids": [315],
        "edevlet_mode": "bakanlik",
    },
    "bagli_kurulus_all": {
        "title": "DETSIS BAGLI KURULUS ALL COLLECTOR",
        "slug": "bagli_kuruluslar_all",
        "kategori_id": 127,
        "statu_ids": [44, 43, 45, 47, 48, 49],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "bagimsiz_duzenleyici": {
        "title": "DETSIS BAGIMSIZ/DUZENLEYICI DENETLEYICI KURULUS COLLECTOR",
        "slug": "bagimsiz_duzenleyici_kuruluslar",
        "kategori_id": 210,
        "statu_ids": [44],
        "edevlet_mode": "bagimsiz_aday",
    },
    "ilgili_kurulus_all": {
        "title": "DETSIS ILGILI KURULUS ALL COLLECTOR",
        "slug": "ilgili_kuruluslar_all",
        "kategori_id": 128,
        "statu_ids": [44, 43, 45, 47, 48],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "iliskili_kurulus_all": {
        "title": "DETSIS ILISKILI KURULUS ALL COLLECTOR",
        "slug": "iliskili_kuruluslar_all",
        "kategori_id": 129,
        "statu_ids": [44, 43, 45, 48],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "koordine_kurulus_all": {
        "title": "DETSIS KOORDINE KURULUS ALL COLLECTOR",
        "slug": "koordine_kuruluslar_all",
        "kategori_id": 131,
        "statu_ids": [44, 43, 45, 48],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "mahalli_idareye_bagli_kurulus_all": {
        "title": "DETSIS MAHALLI IDAREYE BAGLI KURULUS ALL COLLECTOR",
        "slug": "mahalli_idareye_bagli_kuruluslar_all",
        "kategori_id": 202,
        "statu_ids": [43, 48],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "mulki_idareye_bagli_kurulus": {
        "title": "DETSIS MULKI IDAREYE BAGLI KURULUS COLLECTOR",
        "slug": "mulki_idareye_bagli_kuruluslar",
        "kategori_id": 221,
        "statu_ids": [44],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "ozellestirme_kapsamindaki_kurulus": {
        "title": "DETSIS OZELLESTIRME KAPSAMINDAKI KURULUS COLLECTOR",
        "slug": "ozellestirme_kapsamindaki_kuruluslar",
        "kategori_id": 136,
        "statu_ids": [43],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "tasfiye_halindeki_kurulus": {
        "title": "DETSIS TASFIYE HALINDEKI KURULUS COLLECTOR",
        "slug": "tasfiye_halindeki_kuruluslar",
        "kategori_id": 223,
        "statu_ids": [43],
        "edevlet_mode": "bagli_kurulus_aday",
    },
    "il_ozel_idaresi": {
        "title": "DETSIS IL OZEL IDARESI COLLECTOR",
        "slug": "il_ozel_idaresi",
        "kategori_id": 205,
        "statu_ids": [326],
        "edevlet_mode": "bagli_kurulus_aday",
    },
}

DEFAULT_PRESET_ORDER = [
    "cumhurbaskanligi",
    "tbmm_baskanligi",
    "bakanlik",
    "bagimsiz_duzenleyici",
    "yuksekogretim_kurulu",
    "yuksek_yargi_kurulusu",
    "yuksekogretim_kurumu_all",
    "bagli_kurulus_all",
    "ilgili_kurulus_all",
    "iliskili_kurulus_all",
    "koordine_kurulus_all",
    "mulki_idareye_bagli_kurulus",
    "mahalli_idareye_bagli_kurulus_all",
    "il_ozel_idaresi",
    "ozellestirme_kapsamindaki_kurulus",
    "tasfiye_halindeki_kurulus",
    "belediye_all",
]

_thread_local = threading.local()


def get_session() -> requests.Session:
    return core_get_thread_session(
        "detsis_kaysis_pipeline",
        builder=lambda: core_build_session(
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                "Referer": "https://kms.kaysis.gov.tr/",
            }
        ),
    )


def load_json(path: Path) -> dict:
    if not path.exists():
        raise FileNotFoundError(f"Gerekli dosya bulunamadi: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, payload: dict) -> None:
    core_atomic_write_json(path, payload)


def atomic_write_bytes(path: Path, content: bytes) -> None:
    core_atomic_write_bytes(path, content)


def require_json(path: Path, purpose: str) -> dict:
    try:
        return load_json(path)
    except FileNotFoundError as exc:
        raise SystemExit(f"{purpose} once gerekli dosya uretilmeli: {path}") from exc


def request_with_retry(
    method: str,
    url: str,
    *,
    session: requests.Session | None = None,
    retry_message: str | None = None,
    **kwargs,
) -> requests.Response:
    client = session or requests
    return core_request_with_retry(
        client,
        method,
        url,
        max_retries=HTTP_MAX_RETRIES,
        backoff_base=HTTP_BACKOFF_BASE,
        jitter_ratio=0.5,
        retry_statuses=HTTP_RETRY_STATUSES,
        retry_message=retry_message,
        **kwargs,
    )


def get_json(url: str, *, params: dict | None = None) -> dict:
    response = request_with_retry(
        "GET",
        url,
        headers=HEADERS,
        params=params,
        timeout=30,
        retry_message=f"DETSIS JSON yeniden deneniyor: {url}",
    )
    response.raise_for_status()
    return response.json()


def normalize_name(name: str) -> str:
    text = name.upper().strip()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.replace("&", " VE ")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^A-Z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def slugify(text: str) -> str:
    text = normalize_name(text).lower()
    text = text.replace(" ", "_")
    return text[:120].strip("_") or "kurum"


def detect_document_type(title: str, row_text: str) -> str:
    text = normalize_name(f"{title} {row_text}")
    mapping = [
        ("YONETMELIK", ("YONETMELIGI", "YONETMELIK")),
        ("KANUN", (" KANUNU", " KANUN ")),
        ("CUMHURBASKANLIGI_KARARNAMESI", ("CUMHURBASKANLIGI KARARNAMESI",)),
        ("KHK", ("KANUN HUKMUNDE KARARNAME",)),
        ("KARARNAME", ("KARARNAMESI", " KARARNAME ")),
        ("YONERGE", ("YONERGESI", "YONERGE")),
        ("TEBLIG", ("TEBLIGI", "TEBLIG")),
        ("GENELGE", ("GENELGESI", "GENELGE")),
        ("USUL_VE_ESAS", ("USUL VE ESAS",)),
        ("PROTOKOL", ("PROTOKOL",)),
        ("TALIMAT", ("TALIMATI", "TALIMAT")),
        ("IC_TUZUK", ("ICTUZUK", "IC TUZUK", "TUZUGU")),
        ("ESAS", ("ESASLARI", "ESASLAR", "ESAS ")),
        ("KARAR", (" KARARI", " HAKKINDA KARAR")),
    ]
    for doc_type, needles in mapping:
        if any(needle in text for needle in needles):
            return doc_type
    return "DIGER"


def fetch_total() -> dict:
    payload = get_json(BASE + "/toplambirimveanakurumbirimsayisi")
    return payload.get("data", {})


def fetch_page(
    *,
    kategori_id: int,
    statu_id: int,
    page: int,
    page_size: int,
    ozellikli_tur_id: int | None = None,
) -> dict:
    params = {
        "KategoriId": kategori_id,
        "StatuId": statu_id,
        "page": page,
        "pageSize": page_size,
    }
    if ozellikli_tur_id is not None:
        params["OzellikliTurId"] = ozellikli_tur_id
    return get_json(BASE + "/birimler", params=params)


def load_edevlet_names(mode: str) -> list[str]:
    payload = json.loads(EDEVLET_FILE.read_text(encoding="utf-8"))
    names: list[str] = []
    kamu = payload.get("categories", {}).get("Kamu Kurumları", [])
    if mode == "bakanlik":
        for item in kamu:
            name = (item.get("name") or "").strip()
            if "Bakanlığı" in name:
                names.append(name)
    elif mode == "bagimsiz_aday":
        needles = ("Kurulu", "Kurumu", "Merkezi", "Hakem", "Yükseköğretim", "Tahkim")
        for item in kamu:
            name = (item.get("name") or "").strip()
            if any(needle in name for needle in needles):
                names.append(name)
    elif mode == "bagli_kurulus_aday":
        needles = (
            "Başkanlığı",
            "Genel Müdürlüğü",
            "Genel Sekreterliği",
            "Komutanlığı",
            "Müdürlüğü",
        )
        for item in kamu:
            name = (item.get("name") or "").strip()
            if any(needle in name for needle in needles):
                names.append(name)
    return sorted(set(names))


def collect(
    *,
    title: str,
    kategori_id: int,
    statu_ids: list[int],
    page_size: int,
    name_contains: str | None = None,
    ozellikli_tur_ids: list[int] | None = None,
) -> tuple[dict, int]:
    institutions = {}
    total_count_sum = 0

    print("=" * 60)
    print(title)
    print(f"KategoriId={kategori_id} | StatuId={','.join(str(x) for x in statu_ids)}")
    if ozellikli_tur_ids:
        print(f"OzellikliTurId={','.join(str(x) for x in ozellikli_tur_ids)}")
    print("=" * 60)

    for statu_id in statu_ids:
        target_ozellikli_tur_ids = ozellikli_tur_ids or [None]
        for ozellikli_tur_id in target_ozellikli_tur_ids:
            first = fetch_page(
                kategori_id=kategori_id,
                statu_id=statu_id,
                page=1,
                page_size=page_size,
                ozellikli_tur_id=ozellikli_tur_id,
            )
            total_count = int(first.get("totalCount", 0) or 0)
            total_count_sum += total_count
            pages = max(1, (total_count + page_size - 1) // page_size) if total_count else 1
            if ozellikli_tur_id is None:
                print(f"StatuId={statu_id} | Toplam={total_count} | Sayfa={pages}")
            else:
                print(
                    f"StatuId={statu_id} | OzellikliTurId={ozellikli_tur_id} "
                    f"| Toplam={total_count} | Sayfa={pages}"
                )

            payloads = [first]
            for page in range(2, pages + 1):
                payloads.append(
                    fetch_page(
                        kategori_id=kategori_id,
                        statu_id=statu_id,
                        page=page,
                        page_size=page_size,
                        ozellikli_tur_id=ozellikli_tur_id,
                    )
                )

            for payload in payloads:
                for row in payload.get("data", []):
                    detsis_no = row.get("detsisNo")
                    if not detsis_no:
                        continue
                    detsis_no = int(detsis_no)
                    birim_adi = row.get("birimAdi") or ""
                    if name_contains and name_contains not in birim_adi:
                        continue
                    institutions[detsis_no] = {
                        "detsisNo": detsis_no,
                        "birimAdi": birim_adi,
                        "kategoriAdi": row.get("kategoriAdi"),
                        "statuAdi": row.get("statuAdi"),
                        "kurumHiyerarsisi": row.get("kurumHiyerarsisi"),
                    }
    return dict(sorted(institutions.items())), total_count_sum


def clean_old_detsis_outputs() -> int:
    removed = 0
    keep = {
        MASTER_OUT.name,
        MASTER_SUMMARY_OUT.name,
        MEVZUAT_DETAIL_OUT.name,
        MEVZUAT_SUMMARY_OUT.name,
        MEVZUAT_PROGRESS_OUT.name,
        DOWNLOAD_SUMMARY_OUT.name,
    }
    for path in CONFIG_DIR.glob("detsis_*.json"):
        if path.name in keep:
            continue
        path.unlink(missing_ok=True)
        removed += 1
    return removed


def run_collect_master(page_size: int, presets: list[str], clean: bool = True) -> tuple[dict, dict]:
    removed = clean_old_detsis_outputs() if clean else 0
    if clean:
        print(f"[TEMIZLIK] Silinen ara cikti sayisi: {removed}")

    official_totals = fetch_total()
    master = {}
    preset_summaries = []

    print("=" * 60)
    print("DETSIS MASTER COLLECTOR")
    print(f"Preset sayisi={len(presets)}")
    print("=" * 60)

    for index, preset_name in enumerate(presets, start=1):
        preset = PRESETS[preset_name]
        print(f"\n[{index}/{len(presets)}] preset={preset_name}")
        institutions, api_total = collect(
            title=preset["title"],
            kategori_id=preset["kategori_id"],
            statu_ids=preset["statu_ids"],
            page_size=page_size,
            name_contains=preset.get("name_contains"),
            ozellikli_tur_ids=preset.get("ozellikli_tur_ids"),
        )

        added = updated = skipped = 0
        for detsis_no, entry in institutions.items():
            existing = master.get(detsis_no)
            source_presets = list(existing.get("source_presets", [])) if existing else []
            if preset_name not in source_presets:
                source_presets.append(preset_name)

            merged = dict(entry)
            merged["source_presets"] = sorted(source_presets)

            if existing is None:
                master[detsis_no] = merged
                added += 1
            elif existing == merged:
                skipped += 1
            else:
                master[detsis_no] = merged
                updated += 1

        preset_summaries.append(
            {
                "preset": preset_name,
                "slug": preset["slug"],
                "kategori_id": preset["kategori_id"],
                "statu_ids": preset["statu_ids"],
                "ozellikli_tur_ids": preset.get("ozellikli_tur_ids"),
                "name_contains": preset.get("name_contains"),
                "api_total": api_total,
                "collected_total": len(institutions),
                "master_added": added,
                "master_updated": updated,
                "master_skipped": skipped,
                "master_running_total": len(master),
            }
        )
        print(
            f"[MASTER] preset={preset_name} | api={api_total} | collected={len(institutions)} "
            f"| added={added} | updated={updated} | skipped={skipped} | total={len(master)}"
        )

    master_sorted = {str(k): v for k, v in sorted(master.items())}
    summary = {
        "generated_at": datetime.now().isoformat(),
        "official_totals": official_totals,
        "preset_order": presets,
        "preset_count": len(presets),
        "master_total": len(master_sorted),
        "preset_summaries": preset_summaries,
        "clean_removed_count": removed,
    }
    save_json(MASTER_OUT, master_sorted)
    save_json(MASTER_SUMMARY_OUT, summary)
    print(f"\n[KAYIT] {MASTER_OUT}")
    print(f"[KAYIT] {MASTER_SUMMARY_OUT}")
    print(
        f"Master toplam={summary['master_total']}"
        f" | Resmi toplam={summary['official_totals'].get('toplamAnaKurumBirimSayisi')}"
    )
    return master_sorted, summary


def is_mevzuat_table(table) -> bool:
    classes = set(table.get("class") or [])
    if TABLE_CLASSES.issubset(classes):
        return True
    rows = table.find_all("tr")
    if any("trMain" in (row.get("class") or []) for row in rows):
        return True
    heading = table.find_previous(["h2", "h3", "h4"])
    if heading:
        heading_text = normalize_name(heading.get_text(" ", strip=True))
        if "MEVZUAT" in heading_text:
            return True
    return False


def count_mevzuat_rows(table) -> int:
    rows = table.find_all("tr")
    tr_main_count = sum(1 for row in rows if "trMain" in (row.get("class") or []))
    if tr_main_count:
        return tr_main_count
    return max(0, len(rows) - 1)


def analyze_kurum(kurum_id: str, item: dict) -> dict:
    session = get_session()
    response = request_with_retry(
        "GET",
        KAYSIS_KURUM_URL.format(id=kurum_id),
        session=session,
        timeout=30,
        retry_message=f"KAYSIS kurum sayfasi yeniden deneniyor: {kurum_id}",
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    tables = [table for table in soup.find_all("table") if is_mevzuat_table(table)]
    doc_rows = sum(count_mevzuat_rows(table) for table in tables)

    return {
        "detsisNo": int(kurum_id),
        "birimAdi": item.get("birimAdi"),
        "source_presets": item.get("source_presets", []),
        "kaysis_url": KAYSIS_KURUM_URL.format(id=kurum_id),
        "mevzuat_var": doc_rows > 0,
        "mevzuat_table_count": len(tables),
        "mevzuat_row_count": doc_rows,
        "http_status": response.status_code,
    }


def build_mevzuat_summary(detail: dict[str, dict]) -> dict:
    preset_summary: dict[str, dict] = defaultdict(
        lambda: {
            "kurum_total": 0,
            "mevzuatli_kurum": 0,
            "mevzuatsiz_kurum": 0,
            "hata": 0,
            "toplam_mevzuat_satiri": 0,
        }
    )

    total = mevzuatli = mevzuatsiz = hata = toplam_satir = 0
    for item in detail.values():
        total += 1
        if item.get("error"):
            hata += 1
            state = "hata"
        elif item["mevzuat_var"]:
            mevzuatli += 1
            toplam_satir += item["mevzuat_row_count"]
            state = "mevzuatli_kurum"
        else:
            mevzuatsiz += 1
            state = "mevzuatsiz_kurum"

        for preset in item.get("source_presets", []):
            summary = preset_summary[preset]
            summary["kurum_total"] += 1
            summary[state] += 1
            if not item.get("error"):
                summary["toplam_mevzuat_satiri"] += item["mevzuat_row_count"]

    return {
        "generated_at": datetime.now().isoformat(),
        "source_file": str(MASTER_OUT),
        "kurum_total": total,
        "mevzuatli_kurum": mevzuatli,
        "mevzuatsiz_kurum": mevzuatsiz,
        "hata": hata,
        "toplam_mevzuat_satiri": toplam_satir,
        "preset_summary": dict(sorted(preset_summary.items())),
    }


def run_summarize_mevzuat(workers: int, limit: int = 0) -> tuple[dict, dict]:
    master = require_json(MASTER_OUT, "summarize-mevzuat")
    items = list(master.items())
    if limit:
        items = items[:limit]
    target_ids = {kurum_id for kurum_id, _ in items}

    existing_detail: dict[str, dict] = {}
    if MEVZUAT_DETAIL_OUT.exists():
        existing_detail = load_json(MEVZUAT_DETAIL_OUT)

    progress = {}
    if MEVZUAT_PROGRESS_OUT.exists():
        progress = load_json(MEVZUAT_PROGRESS_OUT)
    detail: dict[str, dict] = {kid: val for kid, val in existing_detail.items() if kid in target_ids}
    completed_ids = set(detail)
    pending_items = [(kurum_id, item) for kurum_id, item in items if kurum_id not in completed_ids]

    print("=" * 60)
    print("DETSIS MEVZUAT SUMMARY")
    print(
        f"Kurum sayisi={len(items)} | Workers={workers} | "
        f"resume={len(completed_ids)} | kalan={len(pending_items)}"
    )
    print("=" * 60)

    def flush_progress() -> None:
        detail_sorted = {str(k): detail[k] for k in sorted(detail, key=lambda x: int(x))}
        summary = build_mevzuat_summary(detail_sorted)
        save_json(MEVZUAT_DETAIL_OUT, detail_sorted)
        save_json(MEVZUAT_SUMMARY_OUT, summary)
        save_json(
            MEVZUAT_PROGRESS_OUT,
            {
                "generated_at": datetime.now().isoformat(),
                "completed_total": len(detail_sorted),
                "target_total": len(items),
                "last_completed_id": max(detail_sorted, key=lambda x: int(x)) if detail_sorted else None,
                "source_file": str(MASTER_OUT),
                "resume_hint": "python sources/detsis/detsis_kaysis_pipeline.py summarize-mevzuat",
                "existing_progress_meta": progress,
            },
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(analyze_kurum, kurum_id, item): kurum_id for kurum_id, item in pending_items}
        for index, future in enumerate(as_completed(futures), start=1):
            kurum_id = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {
                    "detsisNo": int(kurum_id),
                    "birimAdi": master[kurum_id].get("birimAdi"),
                    "source_presets": master[kurum_id].get("source_presets", []),
                    "kaysis_url": KAYSIS_KURUM_URL.format(id=kurum_id),
                    "mevzuat_var": False,
                    "mevzuat_table_count": 0,
                    "mevzuat_row_count": 0,
                    "http_status": None,
                    "error": str(exc),
                }
            detail[kurum_id] = result
            completed_total = len(detail)
            if index % SUMMARY_SAVE_EVERY == 0 or completed_total == len(items):
                flush_progress()
            if completed_total % 50 == 0 or completed_total == len(items):
                print(f"[{completed_total}/{len(items)}] tamam")

    detail_sorted = {str(k): detail[k] for k in sorted(detail, key=lambda x: int(x))}
    summary = build_mevzuat_summary(detail_sorted)
    save_json(MEVZUAT_DETAIL_OUT, detail_sorted)
    save_json(MEVZUAT_SUMMARY_OUT, summary)
    MEVZUAT_PROGRESS_OUT.unlink(missing_ok=True)
    print(f"\n[KAYIT] {MEVZUAT_DETAIL_OUT}")
    print(f"[KAYIT] {MEVZUAT_SUMMARY_OUT}")
    print(
        f"Kurum={summary['kurum_total']} | Mevzuatli={summary['mevzuatli_kurum']} "
        f"| Mevzuatsiz={summary['mevzuatsiz_kurum']} | Hata={summary['hata']} "
        f"| Toplam satir={summary['toplam_mevzuat_satiri']}"
    )
    return detail_sorted, summary


def parse_kurum_documents(kurum_id: str, item: dict) -> list[dict]:
    session = get_session()
    response = request_with_retry(
        "GET",
        KAYSIS_KURUM_URL.format(id=kurum_id),
        session=session,
        timeout=30,
        retry_message=f"Belge listesi yeniden deneniyor: {kurum_id}",
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    documents = []

    for table_index, table in enumerate(soup.find_all("table")):
        if not is_mevzuat_table(table):
            continue
        for row_index, tr in enumerate(table.find_all("tr"), start=1):
            links = tr.find_all("a", href=True)
            goster_link = None
            title = ""
            for a in links:
                href = a.get("href") or ""
                if "/Home/Goster/" in href:
                    goster_link = href
                    title = " ".join(a.get_text(" ", strip=True).split()) or title
                    break
            if not goster_link:
                continue
            doc_id = goster_link.rstrip("/").split("/")[-1]
            row_text = " ".join(tr.get_text(" ", strip=True).split())
            if not title:
                title = row_text[:200]
            documents.append(
                {
                    "doc_id": str(doc_id),
                    "title": title,
                    "row_text": row_text,
                    "document_type": detect_document_type(title, row_text),
                    "source_presets": item.get("source_presets", []),
                    "kurum_id": str(kurum_id),
                    "kurum_adi": item.get("birimAdi"),
                    "kurum_url": KAYSIS_KURUM_URL.format(id=kurum_id),
                    "goster_url": KAYSIS_GOSTER_URL.format(id=doc_id),
                    "table_index": table_index,
                    "row_index": row_index,
                }
            )
    return documents


def detect_extension(content: bytes, content_type: str) -> str:
    ctype = (content_type or "").lower()
    if content.startswith(b"%PDF"):
        return ".pdf"
    if "html" in ctype or content[:200].lstrip().startswith(b"<!DOCTYPE html") or b"<html" in content[:500].lower():
        return ".html"
    if "wordprocessingml" in ctype:
        return ".docx"
    if "msword" in ctype:
        return ".doc"
    if content.startswith(b"PK\x03\x04"):
        return ".docx"
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return ".doc"
    return ".bin"


def download_document(doc: dict, base_dir: Path) -> dict:
    kurum_slug = f"{slugify(doc['kurum_adi'])}_{doc['kurum_id']}"
    kurum_dir = base_dir / doc["source_presets"][0] / kurum_slug
    kurum_dir.mkdir(parents=True, exist_ok=True)

    meta_path = kurum_dir / f"meta_{doc['doc_id']}.json"
    existing_meta = meta_path.exists()
    existing_files = list(kurum_dir.glob(f"*_{doc['doc_id']}.*")) + list(kurum_dir.glob(f"{doc['doc_id']}.*"))
    if existing_meta and existing_files:
        existing_file = sorted(existing_files)[0]
        return {
            "doc_id": doc["doc_id"],
            "saved_path": str(existing_file),
            "saved_extension": existing_file.suffix.lower(),
            "kurum_id": doc["kurum_id"],
            "source_preset": doc["source_presets"][0] if doc["source_presets"] else None,
            "skipped_existing": True,
        }

    session = get_session()
    response = request_with_retry(
        "GET",
        doc["goster_url"],
        session=session,
        timeout=60,
        retry_message=f"Belge yeniden deneniyor: {doc['doc_id']}",
    )
    response.raise_for_status()
    content = response.content
    ext = detect_extension(content, response.headers.get("Content-Type", ""))
    file_path = kurum_dir / f"{doc['document_type'].lower()}_{doc['doc_id']}{ext}"

    atomic_write_bytes(file_path, content)
    meta = dict(doc)
    meta.update(
        {
            "saved_extension": ext,
            "saved_path": str(file_path),
            "content_type": response.headers.get("Content-Type"),
            "content_length": len(content),
            "downloaded_at": datetime.now().isoformat(),
            "kurum_slug": kurum_slug,
        }
    )
    save_json(meta_path, meta)
    return {
        "doc_id": doc["doc_id"],
        "saved_path": str(file_path),
        "saved_extension": ext,
        "kurum_id": doc["kurum_id"],
        "source_preset": doc["source_presets"][0] if doc["source_presets"] else None,
        "skipped_existing": False,
    }


def run_download(workers: int, limit_kurum: int = 0, limit_docs: int = 0) -> dict:
    master = require_json(MASTER_OUT, "download")
    mevzuat = require_json(MEVZUAT_DETAIL_OUT, "download")

    eligible_ids = [kid for kid, item in mevzuat.items() if item.get("mevzuat_var")]
    if limit_kurum:
        eligible_ids = eligible_ids[:limit_kurum]

    print("=" * 60)
    print("DETSIS KAYSIS DOWNLOAD")
    print(f"Mevzuatli kurum sayisi={len(eligible_ids)} | Workers={workers}")
    print("=" * 60)

    all_docs: list[dict] = []
    parse_errors = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(parse_kurum_documents, kurum_id, master[kurum_id]): kurum_id for kurum_id in eligible_ids}
        for index, future in enumerate(as_completed(futures), start=1):
            kurum_id = futures[future]
            try:
                docs = future.result()
            except Exception as exc:
                parse_errors += 1
                print(f"[PARSE HATA] kurum={kurum_id} | {exc}")
                docs = []
            all_docs.extend(docs)
            if index % 25 == 0 or index == len(eligible_ids):
                print(f"[KURUM {index}/{len(eligible_ids)}] doc toplam={len(all_docs)} | son={kurum_id}")

    dedup_docs = {}
    for doc in all_docs:
        dedup_docs[doc["doc_id"]] = doc
    docs_to_download = list(dedup_docs.values())
    if limit_docs:
        docs_to_download = docs_to_download[:limit_docs]

    print(f"[DOC] indirilecek benzersiz belge={len(docs_to_download)}")

    results = []
    interrupted = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(download_document, doc, RAW_DIR): doc for doc in docs_to_download}
        try:
            for index, future in enumerate(as_completed(futures), start=1):
                result = future.result()
                results.append(result)
                if index % 100 == 0 or index == len(docs_to_download):
                    print(f"[INDIRME {index}/{len(docs_to_download)}] tamam")
        except KeyboardInterrupt:
            interrupted = True
            for future in futures:
                future.cancel()
            print("\n[INTERRUPT] Indirme manuel olarak durduruldu. Mevcut indirilenler korunuyor.")

    downloaded_count = sum(1 for r in results if not r.get("skipped_existing"))
    skipped_existing_count = sum(1 for r in results if r.get("skipped_existing"))
    summary = {
        "generated_at": datetime.now().isoformat(),
        "kurum_total": len(eligible_ids),
        "discovered_doc_total": len(all_docs),
        "unique_doc_total": len(dedup_docs),
        "processed_total": len(results),
        "downloaded_total": downloaded_count,
        "skipped_existing_total": skipped_existing_count,
        "parse_error_total": parse_errors,
        "interrupted": interrupted,
        "by_extension": dict(sorted({ext: sum(1 for r in results if r["saved_extension"] == ext) for ext in {r['saved_extension'] for r in results}}.items())),
        "output_root": str(RAW_DIR),
    }
    save_json(DOWNLOAD_SUMMARY_OUT, summary)
    print(f"\n[KAYIT] {DOWNLOAD_SUMMARY_OUT}")
    print(
        f"Kurum={summary['kurum_total']} | Kesfedilen belge={summary['discovered_doc_total']} "
        f"| Benzersiz={summary['unique_doc_total']} | Indirilen={summary['downloaded_total']} "
        f"| Varolan atlandi={summary['skipped_existing_total']}"
    )
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DETSIS + KAYSIS unified pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    collect_parser = sub.add_parser("collect-master")
    collect_parser.add_argument("--page-size", type=int, default=100)
    collect_parser.add_argument("--presets", help="Virgulle ayrilmis preset listesi")
    collect_parser.add_argument("--no-clean", action="store_true")

    summary_parser = sub.add_parser("summarize-mevzuat")
    summary_parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    summary_parser.add_argument("--limit", type=int, default=0)

    download_parser = sub.add_parser("download")
    download_parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    download_parser.add_argument("--limit-kurum", type=int, default=0)
    download_parser.add_argument("--limit-docs", type=int, default=0)

    all_parser = sub.add_parser("run-all")
    all_parser.add_argument("--page-size", type=int, default=100)
    all_parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    all_parser.add_argument("--presets", help="Virgulle ayrilmis preset listesi")
    all_parser.add_argument("--limit-kurum", type=int, default=0)
    all_parser.add_argument("--limit-docs", type=int, default=0)
    all_parser.add_argument("--no-clean", action="store_true")

    return parser.parse_args()


def resolve_presets(arg: str | None) -> list[str]:
    if not arg:
        return DEFAULT_PRESET_ORDER
    presets = [part.strip() for part in arg.split(",") if part.strip()]
    invalid = [name for name in presets if name not in PRESETS]
    if invalid:
        raise SystemExit(f"Gecersiz preset(ler): {', '.join(invalid)}")
    return presets


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    def finalize_lifecycle(command: str, summary: dict, *, manifest_count: int = 0) -> None:
        run_finished_at = datetime.now()
        coverage_payload = {
            "generated_at": run_finished_at.isoformat(),
            "summary": {
                "unit_count": 1,
                "tam": 1,
                "eksik": 0,
                "fazla": 0,
                "bos_parse": 0,
                "hata": 0,
                "expected_total": int(summary.get("processed_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                "parsed_total": int(summary.get("processed_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                "ok_total": int(summary.get("downloaded_total", summary.get("mevzuatli_kurum", summary.get("master_total", 0)))),
                "skip_total": int(summary.get("skipped_existing_total", 0)),
                "duplicate_total": 0,
                "fail_total": int(summary.get("parse_error_total", summary.get("hata", 0))),
                "unknown_type_total": 0,
            },
            "items": [
                {
                    "source_key": f"detsis_kaysis:{command}",
                    "source_label": f"DETSIS KAYSIS {command}",
                    "expected_count": int(summary.get("processed_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                    "parsed_count": int(summary.get("processed_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                    "ok": int(summary.get("downloaded_total", summary.get("mevzuatli_kurum", summary.get("master_total", 0)))),
                    "skip": int(summary.get("skipped_existing_total", 0)),
                    "duplicate": 0,
                    "fail": int(summary.get("parse_error_total", summary.get("hata", 0))),
                    "unknown_type": 0,
                    "coverage_status": "tam",
                    "has_failures": int(summary.get("parse_error_total", summary.get("hata", 0))) > 0,
                }
            ],
        }
        write_json_artifact(RAW_DIR, "coverage_report.json", payload=coverage_payload)
        ensure_jsonl_artifact(RAW_DIR, "errors.jsonl")
        write_json_artifact(
            RAW_DIR,
            "manifest.json",
            payload=build_manifest_index(
                source="detsis_kaysis_pipeline",
                manifest_scope="global",
                unit_type="command",
                manifests=[{"unit_key": command, "unit_label": command, "document_count": manifest_count}],
                generated_at=run_finished_at.isoformat(),
            ),
        )
        ensure_jsonl_artifact(RAW_DIR, "removed_docs.jsonl")
        write_run_summary(
            RAW_DIR,
            {
                "source": "detsis_kaysis_pipeline",
                "run_started_at": run_started_at.isoformat(),
                "run_finished_at": run_finished_at.isoformat(),
                "status": "partial" if int(summary.get("parse_error_total", summary.get("hata", 0))) else "success",
                "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
                "mode": {"command": command},
                "scope": {"unit_type": "command", "units_total": 1, "units_processed": 1, "units_failed": 0},
                "documents": {
                    "expected_total": int(summary.get("processed_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                    "discovered_total": int(summary.get("discovered_doc_total", summary.get("master_total", summary.get("kurum_total", 0)))),
                    "downloaded_ok": int(summary.get("downloaded_total", summary.get("mevzuatli_kurum", summary.get("master_total", 0)))),
                    "skipped": int(summary.get("skipped_existing_total", 0)),
                    "duplicates": 0,
                    "failed": int(summary.get("parse_error_total", summary.get("hata", 0))),
                    "bytes_written": 0,
                },
                "coverage": {"status_counts": {"tam": 1, "eksik": 0, "fazla": 0, "bos_parse": 0, "hata": 0}},
                "artifacts": {
                    "coverage_report": "coverage_report.json",
                    "errors": "errors.jsonl",
                    "removed_docs": "removed_docs.jsonl",
                    "manifest_scope": "global",
                },
            },
        )

    if args.command == "collect-master":
        master, summary = run_collect_master(
            page_size=args.page_size,
            presets=resolve_presets(args.presets),
            clean=not args.no_clean,
        )
        finalize_lifecycle("collect-master", summary, manifest_count=len(master))
    elif args.command == "summarize-mevzuat":
        detail, summary = run_summarize_mevzuat(workers=args.workers, limit=args.limit)
        finalize_lifecycle("summarize-mevzuat", summary, manifest_count=len(detail))
    elif args.command == "download":
        summary = run_download(
            workers=args.workers,
            limit_kurum=args.limit_kurum,
            limit_docs=args.limit_docs,
        )
        finalize_lifecycle("download", summary, manifest_count=int(summary.get("unique_doc_total", 0)))
    elif args.command == "run-all":
        run_collect_master(
            page_size=args.page_size,
            presets=resolve_presets(args.presets),
            clean=not args.no_clean,
        )
        run_summarize_mevzuat(workers=args.workers)
        summary = run_download(
            workers=args.workers,
            limit_kurum=args.limit_kurum,
            limit_docs=args.limit_docs,
        )
        finalize_lifecycle("run-all", summary, manifest_count=int(summary.get("unique_doc_total", 0)))


if __name__ == "__main__":
    main()
