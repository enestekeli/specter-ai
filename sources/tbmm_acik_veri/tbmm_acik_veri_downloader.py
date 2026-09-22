#!/usr/bin/env python3
"""TBMM acik veri benzeri public belge hatlarini toplayan indirici.

Ilk kapsam:
  - Son Tutanak: son ham tutanak html/docx linkleri
  - Donemin Tutanak Ozetleri: donem/yasama yili bazli ozet ve acik oylama sayfalari
  - Gelen Kagitlar: donem/yasama yili bazli gelen kagit detail HTML sayfalari
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    Checkpoint,
    CoverageEntry,
    CoverageReport,
    HashRegistry,
    Manifest,
    RemovedRegistry,
    TerminalReporter,
    atomic_append_jsonl,
    atomic_write_bytes,
    atomic_write_json,
    build_manifest_index,
    build_session,
    detect_download_extension,
    ensure_jsonl_artifact,
    get_thread_session,
    metadata_json_path,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://www.tbmm.gov.tr"
TUTANAK_INDEX_URL = BASE_URL + "/Tutanaklar/TutanakMetinleri"
SON_TUTANAK_URL = BASE_URL + "/Tutanaklar/SonTutanak"
GELEN_KAGITLAR_SAMPLE_URL = (
    BASE_URL + "/Gundem/GelenKagitlarListe"
    "?OrtakDonemId=f72877c2-f508-037b-e050-007f01005610"
    "&OrtakYasamaYiliId=f72877d1-dd14-037b-e050-007f01005610"
)
KANUN_TEKLIFLERI_URL = BASE_URL + "/yasama/kanun-teklifleri"
KANUN_TEKLIFLERI_RESULT_URL = BASE_URL + "/Yasama/Kanun-Teklifleri-Sonuc"
KANUN_TEKLIFLERI_DATA_URL = BASE_URL + "/Yasama/Kanun-Teklifleri-Sonuc-Sayfa"
KOMISYON_RAPORLARI_URL = BASE_URL + "/yasama/komisyon-raporlari"
KOMISYON_RAPORLARI_RESULT_URL = BASE_URL + "/Yasama/KomisyonRaporlari-Sonuc"
KOMISYON_RAPORLARI_DATA_URL = BASE_URL + "/Yasama/KomisyonRaporlari-Sonuc-Sayfa"
KANUNLAR_URL = BASE_URL + "/Yasama/Kanunlar"
KANUNLAR_RESULT_URL = BASE_URL + "/Yasama/Kanun-Sorgu-Sonuc"
KANUNLAR_DATA_URL = BASE_URL + "/Yasama/Kanun-Sorgu-Sonuc-Sayfa"
KARARLAR_URL = BASE_URL + "/Yasama/Kararlar"
KARARLAR_RESULT_URL = BASE_URL + "/Yasama/Kararlar-Sonuc"
KARARLAR_DATA_URL = BASE_URL + "/Yasama/Kararlar-Sonuc-Sayfa"
KHK_URL = BASE_URL + "/Yasama/Khklar"
KHK_RESULT_URL = BASE_URL + "/Yasama/Khklar-Sonuc"
KHK_DATA_URL = BASE_URL + "/Yasama/Khklar-Sonuc-Sayfa"
CBK_URL = BASE_URL + "/yasama/cumhurbaskanligi-kararnamaleri"
CBK_RESULT_URL = BASE_URL + "/Yasama/Cumhurbaskanligi-Kararnamaleri-Sonuc"
CBK_DATA_URL = BASE_URL + "/Yasama/Cumhurbaskanligi-Kararnamaleri-Sonuc-Sayfa"
KOMISYON_TUTANAKLARI_URL = BASE_URL + "/Tutanaklar/KomisyonTutanaklari"
GENEL_KURUL_GUNDEMI_URL = BASE_URL + "/Gundem/GenelKurulGundemi"

OUT_DIR = Path("data/raw/mevzuatlar/tbmm_acik_veri")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_tbmm_acik_veri.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_tbmm_acik_veri.json")
COVERAGE_REPORT_FILE = Path("data/registry/tbmm_acik_veri_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/tbmm_acik_veri_manifest_state.json")
LOG_FILE = Path("logs/scrapers/tbmm_acik_veri.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"

MAX_WORKERS = int(os.getenv("TBMM_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("TBMM_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("TBMM_PAGE_DELAY", "0.15"))
DOC_DELAY = float(os.getenv("TBMM_DOC_DELAY", "0.08"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("tbmm_acik_veri", throttle_seconds=0.4)


def _build_session() -> requests.Session:
    session = build_session(pool_connections=6, pool_maxsize=12)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": BASE_URL + "/",
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("tbmm_acik_veri", builder=_build_session)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def slugify(value: str) -> str:
    normalized = normalize_space(value).lower()
    normalized = normalized.translate(str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU"))
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:120] or "kayit"


def fetch_text(url: str) -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        url,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding or "utf-8"
    return response.text


def fetch_json(url: str, *, params: dict[str, Any], referer: str) -> dict[str, Any]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        url,
        params=params,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": referer},
    )
    response.raise_for_status()
    return response.json()


def make_item(
    *,
    category: str,
    title: str,
    source_url: str,
    download_url: str,
    record_type: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    identifier = slugify(f"{category} {title} {download_url or source_url}")
    item = {
        "item_id": f"tbmm_{identifier}",
        "doc_id": f"tbmm_{identifier}",
        "category": category,
        "category_label": category.replace("_", " ").title(),
        "title": normalize_space(title),
        "source_url": source_url,
        "download_url": download_url,
        "record_type": record_type,
    }
    if extra:
        item.update(extra)
    return item


def parse_tutanak_index_page(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    pages: list[dict[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.select('a[href*="/Tutanaklar/DoneminTutanakMetinleri?"]'):
        href = urljoin(BASE_URL, anchor.get("href", "").strip())
        if href in seen:
            continue
        seen.add(href)
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        donem = (query.get("Donem") or [""])[0]
        yasama = (query.get("YasamaYili") or [""])[0]
        if not donem or not yasama:
            continue
        pages.append(
            {
                "donem": donem,
                "yasama_yili": yasama,
                "url": href,
                "label": normalize_space(anchor.get_text(" ", strip=True)) or f"Donem {donem} Yasama {yasama}",
            }
        )
    return pages


def parse_son_tutanak_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "").strip()
        if "cdn.tbmm.gov.tr/TbmmWeb/Tutanak/" not in href:
            continue
        absolute = urljoin(BASE_URL, href)
        if absolute in seen:
            continue
        seen.add(absolute)
        title = normalize_space(anchor.get_text(" ", strip=True)) or Path(urlparse(absolute).path).name
        parsed = urlparse(absolute)
        parts = [part for part in parsed.path.split("/") if part]
        extra = {
            "donem": parts[2] if len(parts) > 2 else "",
            "yasama_yili": parts[3] if len(parts) > 3 else "",
            "birlesim": parts[4] if len(parts) > 4 else "",
        }
        items.append(
            make_item(
                category="son_tutanak",
                title=title,
                source_url=SON_TUTANAK_URL,
                download_url=absolute,
                record_type="binary" if absolute.lower().endswith(".docx") else "html",
                extra=extra,
            )
        )
    return items


def parse_donem_tutanak_page(html: str, *, page_url: str, donem: str, yasama_yili: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for row in soup.select("table.table tr"):
        cells = row.select("td")
        if len(cells) < 4:
            continue
        meeting_title = normalize_space(cells[0].get_text(" ", strip=True))
        meeting_date = normalize_space(cells[1].get_text(" ", strip=True))
        for anchor in row.select("a[href]"):
            href = anchor.get("href", "").strip()
            if "cdn.tbmm.gov.tr/TbmmWeb/Tutanak/" not in href:
                continue
            link_text = normalize_space(anchor.get_text(" ", strip=True))
            category = "tutanak_ozeti" if "ozet" in slugify(link_text) else "acik_oylama_sonucu"
            items.append(
                make_item(
                    category=category,
                    title=f"{meeting_title} {meeting_date} {link_text}",
                    source_url=page_url,
                    download_url=urljoin(BASE_URL, href),
                    record_type="html",
                    extra={
                        "donem": donem,
                        "yasama_yili": yasama_yili,
                        "birlesim": re.search(r"(\d+)", meeting_title).group(1) if re.search(r"(\d+)", meeting_title) else "",
                        "meeting_date": meeting_date,
                    },
                )
            )
    return items


def parse_gelen_kagitlar_index_page(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    pages: list[dict[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.select('a[href*="/Gundem/GelenKagitlarListe?"]'):
        href = urljoin(BASE_URL, anchor.get("href", "").strip().replace("&amp;", "&"))
        if href in seen:
            continue
        seen.add(href)
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        donem_id = (query.get("OrtakDonemId") or [""])[0]
        yasama_id = (query.get("OrtakYasamaYiliId") or [""])[0]
        if not donem_id or not yasama_id:
            continue
        pages.append(
            {
                "url": href,
                "label": normalize_space(anchor.get_text(" ", strip=True)) or "Gelen Kagitlar",
                "ortak_donem_id": donem_id,
                "ortak_yasama_yili_id": yasama_id,
            }
        )
    return pages


def parse_gelen_kagitlar_page(html: str, *, page_url: str, ortak_donem_id: str, ortak_yasama_yili_id: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for row in soup.select("table.table-striped tr"):
        cells = row.select("td")
        anchor = row.select_one('a[href*="/Gundem/GelenKagitDetay/"]')
        if anchor is None or len(cells) < 2:
            continue
        title = normalize_space(cells[0].get_text(" ", strip=True))
        detail_url = urljoin(BASE_URL, anchor.get("href", "").strip())
        meeting_date = normalize_space(cells[1].get_text(" ", strip=True))
        items.append(
            make_item(
                category="gelen_kagit",
                title=f"{title} {meeting_date}",
                source_url=page_url,
                download_url=detail_url,
                record_type="html",
                extra={
                    "ortak_donem_id": ortak_donem_id,
                    "ortak_yasama_yili_id": ortak_yasama_yili_id,
                    "meeting_date": meeting_date,
                },
            )
        )
    return items


def parse_select_options(html: str, *, select_name: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    select = soup.select_one(f'select[name="{select_name}"]')
    if select is None:
        return []
    options: list[dict[str, str]] = []
    for option in select.select("option"):
        value = normalize_space(option.get("value", ""))
        label = normalize_space(option.get_text(" ", strip=True))
        if not value or value == "00000000-0000-0000-0000-000000000000":
            continue
        options.append({"value": value, "label": label})
    return options


def _extract_links_from_html_fragment(fragment_html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(fragment_html or "", "html.parser")
    links: list[tuple[str, str]] = []
    for anchor in soup.select("a[href]"):
        href = normalize_space(anchor.get("href", ""))
        if not href:
            continue
        links.append((normalize_space(anchor.get_text(" ", strip=True)), urljoin(BASE_URL, href)))
    return links


def _extract_text_from_html_fragment(fragment_html: str) -> str:
    soup = BeautifulSoup(fragment_html or "", "html.parser")
    return normalize_space(soup.get_text(" ", strip=True))


def _extract_status(fragment_html: str, *, marker: str) -> str:
    soup = BeautifulSoup(fragment_html or "", "html.parser")
    for bold in soup.select("b"):
        text = normalize_space(bold.get_text(" ", strip=True))
        match = re.search(rf"{re.escape(marker)}\s*:\s*(.+)$", text, re.IGNORECASE)
        if match:
            return normalize_space(match.group(1))
    text = _extract_text_from_html_fragment(fragment_html)
    match = re.search(
        rf"{re.escape(marker)}\s*:\s*(.+?)(?:\s{{2,}}|Diğer Bilgiler|Diger Bilgiler|Metni|$)",
        text,
        re.IGNORECASE,
    )
    return normalize_space(match.group(1)) if match else ""


def parse_kanun_teklifleri_rows(payload: dict[str, Any], *, source_url: str, period_label: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        esas_no = normalize_space(row.get("esasNo", ""))
        title_text = _extract_text_from_html_fragment(row.get("onergeninOzeti", ""))
        short_title = title_text.split(" Teklif ile", 1)[0].strip() if " Teklif ile" in title_text else title_text
        summary_text = short_title or f"Kanun Teklifi {esas_no}"
        status = _extract_status(row.get("onergeninOzeti", ""), marker="Son Durumu")
        links = _extract_links_from_html_fragment(row.get("onergeninOzeti", ""))
        for link_text, href in links:
            if link_text.lower() == "metni":
                items.append(
                    make_item(
                        category="kanun_teklifi_metni",
                        title=f"{esas_no} {summary_text}",
                        source_url=source_url,
                        download_url=href,
                        record_type="binary",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "esas_no": esas_no,
                            "baskanliga_gelis_tarihi": normalize_space(row.get("baskanligaGelisTarihi", "")),
                            "status": status,
                        },
                    )
                )
            elif "KanunTeklifi" in href:
                items.append(
                    make_item(
                        category="kanun_teklifi_detayi",
                        title=f"{esas_no} {summary_text} Diger Bilgiler",
                        source_url=source_url,
                        download_url=href,
                        record_type="html",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "esas_no": esas_no,
                            "baskanliga_gelis_tarihi": normalize_space(row.get("baskanligaGelisTarihi", "")),
                            "status": status,
                        },
                    )
                )
    return items


def parse_komisyon_raporlari_rows(payload: dict[str, Any], *, source_url: str, period_label: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        sira_html = row.get("siraSayisi", "")
        sira_links = _extract_links_from_html_fragment(sira_html)
        if not sira_links:
            continue
        sira_sayisi = normalize_space(_extract_text_from_html_fragment(sira_html))
        title_text = _extract_text_from_html_fragment(row.get("baslik", ""))
        status = _extract_status(row.get("baslik", ""), marker="Şu anki Durumu")
        pdf_url = sira_links[0][1]
        items.append(
            make_item(
                category="komisyon_raporu",
                title=f"Sira {sira_sayisi} {title_text}",
                source_url=source_url,
                download_url=pdf_url,
                record_type="binary",
                extra={
                    "donem": period_label,
                    "sira_sayisi": sira_sayisi,
                    "dagitim_tarihi": normalize_space(row.get("dagitimTarihi", "")),
                    "status": status,
                },
            )
        )
    return items


def parse_kanunlar_rows(payload: dict[str, Any], *, source_url: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        links = _extract_links_from_html_fragment(row.get("kanunlarNoLink", ""))
        if not links:
            continue
        kanun_no = normalize_space(links[0][0])
        detail_url = links[0][1]
        title = normalize_space(row.get("basligi", ""))
        items.append(
            make_item(
                category="kanun_detayi",
                title=f"{kanun_no} {title}",
                source_url=source_url,
                download_url=detail_url,
                record_type="html",
                extra={
                    "kanun_numarasi": kanun_no,
                    "kabul_tarihi": normalize_space(row.get("kabulTarihi", "")),
                },
            )
        )
    return items


def parse_kararlar_rows(payload: dict[str, Any], *, source_url: str, period_label: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        karar_no = normalize_space(row.get("kararNumarasi", ""))
        title_text = _extract_text_from_html_fragment(row.get("kararBasligi", ""))
        decision_type = _extract_status(row.get("kararBasligi", ""), marker="Karar Tipi")
        links = _extract_links_from_html_fragment(row.get("kararBasligi", ""))
        for link_text, href in links:
            if "Kararının Metni" in link_text or "/KararMetni/" in href:
                items.append(
                    make_item(
                        category="tbmm_karari_metni",
                        title=f"{karar_no} {title_text}",
                        source_url=source_url,
                        download_url=href,
                        record_type="html",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "karar_numarasi": karar_no,
                            "kabul_tarihi": normalize_space(row.get("kararKabulTarihi", "")),
                            "karar_tipi": decision_type,
                        },
                    )
                )
            elif "/Yasama/Karar/" in href:
                items.append(
                    make_item(
                        category="tbmm_karari_detayi",
                        title=f"{karar_no} {title_text} Diger Bilgiler",
                        source_url=source_url,
                        download_url=href,
                        record_type="html",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "karar_numarasi": karar_no,
                            "kabul_tarihi": normalize_space(row.get("kararKabulTarihi", "")),
                            "karar_tipi": decision_type,
                        },
                    )
                )
    return items


def parse_khk_rows(payload: dict[str, Any], *, source_url: str, period_label: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        title_text = _extract_text_from_html_fragment(row.get("ozet", ""))
        status = _extract_status(row.get("ozet", ""), marker="Son Durumu")
        esas_no = normalize_space(row.get("esasNo", ""))
        khk_no = normalize_space(row.get("khkNo", ""))
        for link_text, href in _extract_links_from_html_fragment(row.get("ozet", "")):
            if "Khk/" in href or "Diğer Bilgiler" in link_text or "Diger Bilgiler" in link_text:
                items.append(
                    make_item(
                        category="khk_detayi",
                        title=f"{esas_no or khk_no} {title_text} Diger Bilgiler",
                        source_url=source_url,
                        download_url=href,
                        record_type="html",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "esas_no": esas_no,
                            "khk_no": khk_no,
                            "baskanliga_gelis_tarihi": normalize_space(row.get("baskanligaGelisTarihi", "")),
                            "status": status,
                        },
                    )
                )
    return items


def parse_cbk_rows(payload: dict[str, Any], *, source_url: str, period_label: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        title_text = _extract_text_from_html_fragment(row.get("ozet", ""))
        status = _extract_status(row.get("ozet", ""), marker="Son Durumu")
        esas_no = normalize_space(row.get("esasNo", ""))
        ohal_no = normalize_space(row.get("ohalNo", ""))
        for link_text, href in _extract_links_from_html_fragment(row.get("ozet", "")):
            if "CumhurbaskanligiKararnamesi" in href or "Diğer Bilgiler" in link_text or "Diger Bilgiler" in link_text:
                items.append(
                    make_item(
                        category="cumhurbaskanligi_kararnamesi_detayi",
                        title=f"{esas_no or ohal_no} {title_text} Diger Bilgiler",
                        source_url=source_url,
                        download_url=href,
                        record_type="html",
                        extra={
                            "donem_yasama_yili": normalize_space(row.get("donemiVeYasamaYili", period_label)),
                            "esas_no": esas_no,
                            "ohal_no": ohal_no,
                            "baskanliga_gelis_tarihi": normalize_space(row.get("baskanligaGelisTarihi", "")),
                            "status": status,
                        },
                    )
                )
    return items


def parse_komisyon_tutanak_index_page(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    pages: list[dict[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.select('a[href*="/Tutanaklar/KomisyonTutanaklariDonemListele?"]'):
        href = urljoin(BASE_URL, anchor.get("href", "").strip().replace("&amp;", "&"))
        if href in seen:
            continue
        seen.add(href)
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        komisyon_kodu = (query.get("Kodu") or [""])[0]
        tur = (query.get("Tur") or [""])[0]
        if not komisyon_kodu:
            continue
        pages.append(
            {
                "url": href,
                "komisyon_kodu": komisyon_kodu,
                "tur": tur,
                "label": normalize_space(anchor.get_text(" ", strip=True)),
            }
        )
    return pages


def parse_komisyon_tutanak_donem_page(html: str, *, page_url: str, komisyon_kodu: str, komisyon_label: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    pages: list[dict[str, str]] = []
    seen: set[str] = set()
    for anchor in soup.select('a[href*="/Tutanaklar/KomisyonTutanaklariDonemTutanaklari?"]'):
        href = urljoin(BASE_URL, anchor.get("href", "").strip().replace("&amp;", "&"))
        if href in seen:
            continue
        seen.add(href)
        parsed = urlparse(href)
        query = parse_qs(parsed.query)
        donem_kodu = (query.get("DonemKodu") or [""])[0]
        yasama_yili = (query.get("YasamaYili") or [""])[0]
        pages.append(
            {
                "url": href,
                "source_url": page_url,
                "komisyon_kodu": komisyon_kodu,
                "komisyon_label": komisyon_label,
                "donem_kodu": donem_kodu,
                "yasama_yili": yasama_yili,
                "label": normalize_space(anchor.get_text(" ", strip=True)),
            }
        )
    return pages


def parse_komisyon_tutanak_year_page(
    html: str,
    *,
    page_url: str,
    komisyon_label: str,
    donem_kodu: str,
    yasama_yili: str,
) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for row in soup.select("table.table-striped tr"):
        cells = row.select("td")
        anchor = row.select_one('a[href*="/Tutanaklar/TutanakGoster/"]')
        if anchor is None or len(cells) < 2:
            continue
        meeting_label = normalize_space(cells[0].get_text(" ", strip=True))
        title = normalize_space(cells[1].get_text(" ", strip=True))
        detail_url = urljoin(BASE_URL, anchor.get("href", "").strip())
        items.append(
            make_item(
                category="komisyon_tutanagi",
                title=f"{komisyon_label} {meeting_label} {title}",
                source_url=page_url,
                download_url=detail_url,
                record_type="html",
                extra={
                    "komisyon": komisyon_label,
                    "donem_kodu": donem_kodu,
                    "yasama_yili": yasama_yili,
                    "meeting_label": meeting_label,
                },
            )
        )
    return items


def parse_genel_kurul_gundemi_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = [
        make_item(
            category="genel_kurul_gundemi",
            title="Genel Kurul Gundemi",
            source_url=GENEL_KURUL_GUNDEMI_URL,
            download_url=GENEL_KURUL_GUNDEMI_URL,
            record_type="html",
        )
    ]
    seen: set[str] = set()
    for anchor in soup.select('a[href$=".pdf"], a[href*="cdn.tbmm.gov.tr"]'):
        href = urljoin(BASE_URL, anchor.get("href", "").strip())
        if not href.lower().endswith(".pdf") or href in seen:
            continue
        seen.add(href)
        title = normalize_space(anchor.get_text(" ", strip=True)) or Path(urlparse(href).path).name
        items.append(
            make_item(
                category="genel_kurul_gundemi_eki",
                title=title,
                source_url=GENEL_KURUL_GUNDEMI_URL,
                download_url=href,
                record_type="binary",
            )
        )
    return items


def iter_kanun_teklifleri_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        form_html = fetch_text(KANUN_TEKLIFLERI_URL)
        periods = parse_select_options(form_html, select_name="DonemYasamaYili")
    except Exception as exc:
        log.error("TBMM kanun teklifleri form failed: %s", exc)
        return [], {"kanun_teklifleri_form"}

    for period in periods:
        start = 0
        page_size = 100
        while True:
            try:
                payload = fetch_json(
                    KANUN_TEKLIFLERI_DATA_URL,
                    params={
                        "draw": 1,
                        "start": start,
                        "length": page_size,
                        "DonemYasamaYili": period["value"],
                        "TaksimNo": "0",
                        "TeklifSicil": "00000000-0000-0000-0000-000000000000",
                        "IlkImzaSahibi": "false",
                        "SonDurumu": "00000000-0000-0000-0000-000000000000",
                        "EsasNumarasi": "",
                        "BaslangicTarihi": "",
                        "BitisTarihi": "",
                        "MetinArama": "",
                        "IcerikArama": "",
                    },
                    referer=KANUN_TEKLIFLERI_RESULT_URL,
                )
            except Exception as exc:
                log.error("TBMM kanun teklifleri data failed: %s | %s", period["label"], exc)
                failed_units.add(f"kanun_teklifleri:{period['label']}")
                break

            rows = payload.get("data") or []
            if not rows:
                break
            items.extend(parse_kanun_teklifleri_rows(payload, source_url=KANUN_TEKLIFLERI_RESULT_URL, period_label=period["label"]))
            if limit and len(items) >= limit:
                return items[:limit], failed_units
            start += page_size
            if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
                break
            time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_komisyon_raporlari_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        form_html = fetch_text(KOMISYON_RAPORLARI_URL)
        periods = parse_select_options(form_html, select_name="OrtakDonemId")
    except Exception as exc:
        log.error("TBMM komisyon raporlari form failed: %s", exc)
        return [], {"komisyon_raporlari_form"}

    for period in periods:
        start = 0
        page_size = 100
        while True:
            try:
                payload = fetch_json(
                    KOMISYON_RAPORLARI_DATA_URL,
                    params={
                        "draw": 1,
                        "start": start,
                        "length": page_size,
                        "Donem": period["label"],
                        "OrtakDonemId": period["value"],
                        "SiraSayisiNumarasi": "",
                        "BaslangicTarihi": "",
                        "BitisTarihi": "",
                        "Kelime": "",
                    },
                    referer=KOMISYON_RAPORLARI_RESULT_URL,
                )
            except Exception as exc:
                log.error("TBMM komisyon raporlari data failed: %s | %s", period["label"], exc)
                failed_units.add(f"komisyon_raporlari:{period['label']}")
                break

            rows = payload.get("data") or []
            if not rows:
                break
            items.extend(parse_komisyon_raporlari_rows(payload, source_url=KOMISYON_RAPORLARI_RESULT_URL, period_label=period["label"]))
            if limit and len(items) >= limit:
                return items[:limit], failed_units
            start += page_size
            if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
                break
            time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_kanunlar_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    start = 0
    page_size = 100
    while True:
        try:
            payload = fetch_json(
                KANUNLAR_DATA_URL,
                params={
                    "draw": 1,
                    "start": start,
                    "length": page_size,
                    "KanunNumarasi": "",
                    "KanunKabuluBaslangicTarihi": "",
                    "KanunKabuluBitisTarihi": "",
                    "ResmiGazetedeYayimiBaslangicTarihi": "",
                    "ResmiGazetedeYayimiBitisTarihi": "",
                    "KanunBasligi": "",
                    "GecmisDonemdeArama": "false",
                },
                referer=KANUNLAR_RESULT_URL,
            )
        except Exception as exc:
            log.error("TBMM kanunlar data failed: %s", exc)
            failed_units.add("kanunlar")
            break
        rows = payload.get("data") or []
        if not rows:
            break
        items.extend(parse_kanunlar_rows(payload, source_url=KANUNLAR_RESULT_URL))
        if limit and len(items) >= limit:
            return items[:limit], failed_units
        start += page_size
        if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
            break
        time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_kararlar_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        form_html = fetch_text(KARARLAR_URL)
        periods = parse_select_options(form_html, select_name="DonemYasamaYili")
    except Exception as exc:
        log.error("TBMM kararlar form failed: %s", exc)
        return [], {"kararlar_form"}

    for period in periods:
        start = 0
        page_size = 100
        while True:
            try:
                payload = fetch_json(
                    KARARLAR_DATA_URL,
                    params={
                        "draw": 1,
                        "start": start,
                        "length": page_size,
                        "DonemYasamaYili": period["value"],
                        "KararTurId": "00000000-0000-0000-0000-000000000000",
                        "KararNumarasi": "",
                        "KararKabulBaslangicTarihi": "",
                        "KararKabulBitisTarihi": "",
                        "KararBaslik": "",
                    },
                    referer=KARARLAR_RESULT_URL,
                )
            except Exception as exc:
                log.error("TBMM kararlar data failed: %s | %s", period["label"], exc)
                failed_units.add(f"kararlar:{period['label']}")
                break
            rows = payload.get("data") or []
            if not rows:
                break
            items.extend(parse_kararlar_rows(payload, source_url=KARARLAR_RESULT_URL, period_label=period["label"]))
            if limit and len(items) >= limit:
                return items[:limit], failed_units
            start += page_size
            if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
                break
            time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_khk_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        form_html = fetch_text(KHK_URL)
        periods = parse_select_options(form_html, select_name="DonemYasamaYili")
    except Exception as exc:
        log.error("TBMM khk form failed: %s", exc)
        return [], {"khk_form"}
    periods.append({"value": "00000000-0000-0000-0000-000000000000", "label": "Son Donem Tum Yasama Yillari"})
    seen_periods: set[str] = set()
    for period in periods:
        if period["value"] in seen_periods:
            continue
        seen_periods.add(period["value"])
        start = 0
        page_size = 100
        while True:
            try:
                payload = fetch_json(
                    KHK_DATA_URL,
                    params={
                        "draw": 1,
                        "start": start,
                        "length": page_size,
                        "DonemYasamaYili": period["value"],
                        "SonDurumu": "00000000-0000-0000-0000-000000000000",
                        "EsasNumarasi": "",
                        "KhkNumarasi": "",
                        "BaslangicTarihi": "",
                        "BitisTarihi": "",
                        "Ozeti": "",
                        "IcerikArama": "",
                    },
                    referer=KHK_RESULT_URL,
                )
            except Exception as exc:
                log.error("TBMM khk data failed: %s | %s", period["label"], exc)
                failed_units.add(f"khk:{period['label']}")
                break
            rows = payload.get("data") or []
            if not rows:
                break
            items.extend(parse_khk_rows(payload, source_url=KHK_RESULT_URL, period_label=period["label"]))
            if limit and len(items) >= limit:
                return items[:limit], failed_units
            start += page_size
            if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
                break
            time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_cbk_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        form_html = fetch_text(CBK_URL)
        periods = parse_select_options(form_html, select_name="DonemYasamaYili")
    except Exception as exc:
        log.error("TBMM cbk form failed: %s", exc)
        return [], {"cbk_form"}
    periods.append({"value": "00000000-0000-0000-0000-000000000000", "label": "Son Donem Tum Yasama Yillari"})
    seen_periods: set[str] = set()
    for period in periods:
        if period["value"] in seen_periods:
            continue
        seen_periods.add(period["value"])
        start = 0
        page_size = 100
        while True:
            try:
                payload = fetch_json(
                    CBK_DATA_URL,
                    params={
                        "draw": 1,
                        "start": start,
                        "length": page_size,
                        "DonemYasamaYili": period["value"],
                        "SonDurumu": "00000000-0000-0000-0000-000000000000",
                        "EsasNumarasi": "",
                        "OhalNumarasi": "",
                        "BaslangicTarihi": "",
                        "BitisTarihi": "",
                        "Ozeti": "",
                        "IcerikArama": "",
                        "SonDonemmi": "true",
                    },
                    referer=CBK_RESULT_URL,
                )
            except Exception as exc:
                log.error("TBMM cbk data failed: %s | %s", period["label"], exc)
                failed_units.add(f"cbk:{period['label']}")
                break
            rows = payload.get("data") or []
            if not rows:
                break
            items.extend(parse_cbk_rows(payload, source_url=CBK_RESULT_URL, period_label=period["label"]))
            if limit and len(items) >= limit:
                return items[:limit], failed_units
            start += page_size
            if start >= int(payload.get("recordsFiltered") or payload.get("recordsTotal") or 0):
                break
            time.sleep(PAGE_DELAY)
    return items, failed_units


def iter_komisyon_tutanaklari_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    items: list[dict[str, Any]] = []
    failed_units: set[str] = set()
    try:
        index_html = fetch_text(KOMISYON_TUTANAKLARI_URL)
        commission_pages = parse_komisyon_tutanak_index_page(index_html)
    except Exception as exc:
        log.error("TBMM komisyon tutanaklari index failed: %s", exc)
        return [], {"komisyon_tutanaklari_index"}

    for commission_page in commission_pages:
        try:
            html = fetch_text(commission_page["url"])
            year_pages = parse_komisyon_tutanak_donem_page(
                html,
                page_url=commission_page["url"],
                komisyon_kodu=commission_page["komisyon_kodu"],
                komisyon_label=commission_page["label"],
            )
        except Exception as exc:
            log.error("TBMM komisyon donem page failed: %s | %s", commission_page["url"], exc)
            failed_units.add(f"komisyon_tutanak:{commission_page['komisyon_kodu']}")
            continue
        for year_page in year_pages:
            try:
                time.sleep(PAGE_DELAY)
                html = fetch_text(year_page["url"])
                items.extend(
                    parse_komisyon_tutanak_year_page(
                        html,
                        page_url=year_page["url"],
                        komisyon_label=year_page["komisyon_label"],
                        donem_kodu=year_page["donem_kodu"],
                        yasama_yili=year_page["yasama_yili"],
                    )
                )
                if limit and len(items) >= limit:
                    return items[:limit], failed_units
            except Exception as exc:
                log.error("TBMM komisyon tutanak year failed: %s | %s", year_page["url"], exc)
                failed_units.add(f"komisyon_tutanak_yil:{year_page['komisyon_kodu']}:{year_page['yasama_yili']}")
    return items, failed_units


def iter_genel_kurul_gundemi_items() -> tuple[list[dict[str, Any]], set[str]]:
    try:
        html = fetch_text(GENEL_KURUL_GUNDEMI_URL)
    except Exception as exc:
        log.error("TBMM genel kurul gundemi failed: %s", exc)
        return [], {"genel_kurul_gundemi"}
    return parse_genel_kurul_gundemi_page(html), set()


def collect_all_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    discovered: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    failed_units: set[str] = set()

    def add_items(items: list[dict[str, Any]]) -> bool:
        for item in items:
            if item["doc_id"] in seen_ids:
                continue
            seen_ids.add(item["doc_id"])
            discovered.append(item)
            if limit and len(discovered) >= limit:
                return True
        return False

    try:
        if add_items(parse_son_tutanak_page(fetch_text(SON_TUTANAK_URL))):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM son tutanak fetch failed: %s", exc)
        failed_units.add("son_tutanak")

    try:
        kanun_items, kanun_failed_units = iter_kanun_teklifleri_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(kanun_failed_units)
        if add_items(kanun_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM kanun teklifleri listing failed: %s", exc)
        failed_units.add("kanun_teklifleri")

    try:
        komisyon_items, komisyon_failed_units = iter_komisyon_raporlari_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(komisyon_failed_units)
        if add_items(komisyon_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM komisyon raporlari listing failed: %s", exc)
        failed_units.add("komisyon_raporlari")

    try:
        kanunlar_items, kanunlar_failed_units = iter_kanunlar_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(kanunlar_failed_units)
        if add_items(kanunlar_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM kanunlar listing failed: %s", exc)
        failed_units.add("kanunlar")

    try:
        kararlar_items, kararlar_failed_units = iter_kararlar_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(kararlar_failed_units)
        if add_items(kararlar_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM kararlar listing failed: %s", exc)
        failed_units.add("kararlar")

    try:
        khk_items, khk_failed_units = iter_khk_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(khk_failed_units)
        if add_items(khk_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM khk listing failed: %s", exc)
        failed_units.add("khk")

    try:
        cbk_items, cbk_failed_units = iter_cbk_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(cbk_failed_units)
        if add_items(cbk_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM cbk listing failed: %s", exc)
        failed_units.add("cbk")

    try:
        komisyon_tutanak_items, komisyon_tutanak_failed_units = iter_komisyon_tutanaklari_items(limit=max(limit - len(discovered), 0) if limit else 0)
        failed_units.update(komisyon_tutanak_failed_units)
        if add_items(komisyon_tutanak_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM komisyon tutanaklari listing failed: %s", exc)
        failed_units.add("komisyon_tutanaklari")

    try:
        genel_kurul_gundemi_items, genel_kurul_gundemi_failed_units = iter_genel_kurul_gundemi_items()
        failed_units.update(genel_kurul_gundemi_failed_units)
        if add_items(genel_kurul_gundemi_items):
            return discovered, failed_units
    except Exception as exc:
        log.error("TBMM genel kurul gundemi listing failed: %s", exc)
        failed_units.add("genel_kurul_gundemi")

    try:
        tutanak_index_html = fetch_text(TUTANAK_INDEX_URL)
        tutanak_pages = parse_tutanak_index_page(tutanak_index_html)
    except Exception as exc:
        log.error("TBMM tutanak index failed: %s", exc)
        tutanak_pages = []
        failed_units.add("tutanak_index")

    for page in tutanak_pages:
        try:
            time.sleep(PAGE_DELAY)
            html = fetch_text(page["url"])
            if add_items(
                parse_donem_tutanak_page(html, page_url=page["url"], donem=page["donem"], yasama_yili=page["yasama_yili"])
            ):
                return discovered, failed_units
        except Exception as exc:
            log.error("TBMM donem tutanak page failed: %s | %s", page["url"], exc)
            failed_units.add(f"tutanak:{page['donem']}:{page['yasama_yili']}")

    try:
        gelen_index_html = fetch_text(GELEN_KAGITLAR_SAMPLE_URL)
        gelen_pages = parse_gelen_kagitlar_index_page(gelen_index_html)
    except Exception as exc:
        log.error("TBMM gelen kagitlar index failed: %s", exc)
        gelen_pages = []
        failed_units.add("gelen_kagitlar_index")

    for page in gelen_pages:
        try:
            time.sleep(PAGE_DELAY)
            html = fetch_text(page["url"])
            if add_items(
                parse_gelen_kagitlar_page(
                    html,
                    page_url=page["url"],
                    ortak_donem_id=page["ortak_donem_id"],
                    ortak_yasama_yili_id=page["ortak_yasama_yili_id"],
                )
            ):
                return discovered, failed_units
        except Exception as exc:
            log.error("TBMM gelen kagitlar page failed: %s | %s", page["url"], exc)
            failed_units.add(f"gelen_kagit:{page['ortak_donem_id']}:{page['ortak_yasama_yili_id']}")

    return discovered, failed_units


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def download_resource(item: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    session = get_session()
    time.sleep(DOC_DELAY)
    response = request_with_retry(
        session,
        "GET",
        item["download_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        stream=True,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    content = response.content
    extension = detect_download_extension(content, response.headers.get("Content-Type", ""), item["download_url"])
    if not extension:
        extension = Path(urlparse(item["download_url"]).path).suffix.lower() or (".html" if item["record_type"] == "html" else ".bin")
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "tbmm_acik_veri",
        path_hint=str(final_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": extension,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": extension,
    }


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{slugify(item['title'])}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)

    if checkpoint.is_done(doc_id) and meta_path.exists():
        return {"status": "skip", "had_artifact": False, "item": item, "bytes_written": 0}

    if dry_run:
        guessed_extension = Path(urlparse(item["download_url"]).path).suffix.lower() or (".html" if item["record_type"] == "html" else ".bin")
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(OUT_DIR / f"{artifact_stem}{guessed_extension}"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_result = download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    payload = dict(item)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_result["status"],
            "saved_extension": artifact_result.get("saved_extension", ""),
        }
    )
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_result["status"] == "downloaded")
    return {"status": artifact_result["status"], "had_artifact": artifact_result["status"] == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(*, category_to_items: dict[str, list[dict[str, Any]]], results: list[dict[str, Any]], failed_units: set[str]) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for category in sorted(category_to_items):
        items = category_to_items[category]
        category_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"tbmm_acik_veri:{category}",
                source_label=f"TBMM {category}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in category_results if result["status"] == "downloaded"),
                skip=sum(1 for result in category_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in category_results if result["status"] == "duplicate"),
                fail=sum(1 for result in category_results if result["status"] == "error"),
                has_failures=category in failed_units or any(result["status"] == "error" for result in category_results),
                extra={"category": category, "document_count": len(items)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TBMM acik veri public belge indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    return parser.parse_known_args()[0]


def main() -> None:
    args = parse_args()
    run_started_at = datetime.now()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "metadata").mkdir(parents=True, exist_ok=True)

    checkpoint = Checkpoint(CHECKPOINT_FILE)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE)
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="tbmm_acik_veri",
        unit_key="tbmm_acik_veri",
        unit_label="TBMM Acik Veri",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if COVERAGE_REPORT_FILE.exists():
            COVERAGE_REPORT_FILE.unlink()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()
        if REMOVED_DOCS_FILE.exists():
            REMOVED_DOCS_FILE.unlink()

    terminal.info("listeleme basladi", workers=args.workers, dry_run=args.dry_run, limit=args.limit or 0)
    try:
        discovered, failed_units = collect_all_items(limit=args.limit)
    except Exception as exc:
        write_error_event({"source": "tbmm_acik_veri", "code": "listing_failed", "message": str(exc)})
        raise

    category_to_items: dict[str, list[dict[str, Any]]] = {}
    for item in discovered:
        category_to_items.setdefault(item["category"], []).append(item)
    terminal.info("listeleme tamamlandi", bulunan=len(discovered), kategori=len(category_to_items), basarisiz=len(failed_units))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("TBMM kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "tbmm_acik_veri", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item for item in discovered}
            completed = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("TBMM kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "tbmm_acik_veri", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(category_to_items=category_to_items, results=results, failed_units=failed_units):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for result in results if result["status"] == "downloaded")
    skipped = sum(1 for result in results if result["status"] == "skip")
    duplicates = sum(1 for result in results if result["status"] == "duplicate")
    failed = sum(1 for result in results if result["status"] == "error")
    dry_run_count = sum(1 for result in results if result["status"] == "dry_run")
    processed_items = [result["item"] for result in results if result.get("item")]

    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"][:220],
            "category": item["category"],
            "category_label": item["category_label"],
            "record_type": item["record_type"],
            "source_url": item["source_url"],
            "download_url": item["download_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in processed_items
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(entry["doc_id"], source="tbmm_acik_veri", unit_key="tbmm_acik_veri", unit_label="TBMM Acik Veri", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="tbmm_acik_veri", unit_key="tbmm_acik_veri", unit_label="TBMM Acik Veri", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="tbmm_acik_veri",
            manifest_scope="global",
            unit_type="document",
            manifests=[{"unit_key": "tbmm_acik_veri", "unit_label": "TBMM Acik Veri", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "tbmm_acik_veri",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_units) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run},
            "scope": {
                "unit_type": "category",
                "units_total": len(category_to_items) + len(failed_units),
                "units_processed": len(category_to_items),
                "units_failed": len(failed_units),
            },
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "bytes_written": sum(int(result.get("bytes_written", 0)) for result in results),
            },
            "coverage": {
                "status_counts": {
                    "tam": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "tam"),
                    "eksik": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "eksik"),
                    "fazla": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "fazla"),
                    "bos_parse": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "bos_parse"),
                    "hata": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "hata"),
                }
            },
            "artifacts": {
                "coverage_report": "coverage_report.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "global",
                "manifest_state_updated": full_scope_run,
            },
        },
    )

    log.info(
        "TBMM acik veri tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s",
        len(discovered),
        downloaded_ok,
        skipped,
        duplicates,
        failed,
        dry_run_count,
    )
    terminal.summary(
        "calistirma tamamlandi",
        belgeler=len(discovered),
        ok=downloaded_ok,
        skip=skipped,
        duplicate=duplicates,
        fail=failed,
        dry_run=dry_run_count,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
