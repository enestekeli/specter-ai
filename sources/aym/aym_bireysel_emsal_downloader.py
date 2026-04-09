#!/usr/bin/env python3
"""AYM bireysel basvuru kabul edilebilirlik emsal kararlari indirici."""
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
from urllib.parse import urljoin

import requests
import urllib3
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
    atomic_write_json,
    build_manifest_index,
    build_session,
    ensure_jsonl_artifact,
    get_thread_session,
    metadata_json_path,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry
from sources.aym.aym_common import tr_date_to_iso


BASE_URL = "https://www.anayasa.gov.tr"
INDEX_URL = (
    BASE_URL
    + "/tr/bireysel-basvuru/"
    + "bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/"
)
DECISION_BASE_URL = "https://kararlarbilgibankasi.anayasa.gov.tr"

OUT_DIR = Path("data/raw/aym_bireysel_emsal_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_aym_bireysel_emsal.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_aym_bireysel_emsal.json")
COVERAGE_REPORT_FILE = Path("data/registry/aym_bireysel_emsal_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/aym_bireysel_emsal_manifest_state.json")
LOG_FILE = Path("logs/scrapers/aym_bireysel_emsal_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"

MAX_WORKERS = int(os.getenv("AYM_BB_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("AYM_BB_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("AYM_BB_PAGE_DELAY", "0.15"))
DOC_DELAY = float(os.getenv("AYM_BB_DOC_DELAY", "0.08"))

GENERIC_CATEGORY_TEXTS = {
    "bireysel basvuru kabul edilebilirlik kriterlerine ait emsal kararlar",
    "emsal kararlar",
}
SUMMARY_FIELD_LABELS = {
    "Karari Veren Birim",
    "Karar Turu (Basvuru Sonucu)",
    "Kunye",
    "Basvuru Adi",
    "Basvuru No",
    "Basvuru Tarihi",
    "Karar Tarihi",
    "Resmi Gazete Tarihi - Sayisi",
    "Basin Duyurusu",
}
NOISE_PARAGRAPHS = {
    "Kelime Ara:",
    "Sozcuklerden Herhangi Birini Ara:",
    "Bu Sozcuk/lerin Bulunmadigi Metinleri Ara:",
    "Basvuru No :",
    "Basvuru Adi :",
    "Basvuru Tarihi :",
    "Karar Tarihi:",
    "Karari Veren Birim :",
    "Karar Turu (Basvuru Sonucu) :",
    "Resmi Gazete Tarihi - Sayisi :",
    "Basin Duyurusu :",
    "Hak/Ozgurluk :",
    "Mudahale Iddiasi :",
    "Sonuc :",
    "Giderim :",
    "Mevzuat Turu:",
    "Mevzuat Tarihi/Numarasi - Ismi",
    "Madde Numarasi:",
    "-",
    "/",
}

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("aym_bireysel_emsal", throttle_seconds=0.4)


def _build_session() -> requests.Session:
    session = build_session(pool_connections=6, pool_maxsize=12)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": INDEX_URL,
        }
    )
    session.verify = False
    return session


def get_session() -> requests.Session:
    return get_thread_session("aym_bireysel_emsal", builder=_build_session)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def to_ascii_key(value: str) -> str:
    return (
        normalize_space(value)
        .replace("ı", "i")
        .replace("İ", "I")
        .replace("ğ", "g")
        .replace("Ğ", "G")
        .replace("ş", "s")
        .replace("Ş", "S")
        .replace("ç", "c")
        .replace("Ç", "C")
        .replace("ö", "o")
        .replace("Ö", "O")
        .replace("ü", "u")
        .replace("Ü", "U")
    )


def slugify(value: str) -> str:
    normalized = to_ascii_key(value).lower()
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:120] or "kayit"


def fetch_html(url: str) -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        url,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
        verify=False,
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding or "utf-8"
    return response.text


def parse_index_page(html: str) -> list[dict[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    categories: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    for anchor in soup.select("a[href]"):
        href = urljoin(INDEX_URL, anchor.get("href", "").strip())
        if not href.startswith(INDEX_URL) or href.rstrip("/") == INDEX_URL.rstrip("/") or href.endswith("/#"):
            continue
        if href in seen_urls:
            continue
        label = normalize_space(anchor.get_text(" ", strip=True))
        key = href.rstrip("/").rsplit("/", 1)[-1]
        if not key:
            continue
        seen_urls.add(href)
        categories.append({"key": key, "label": label or key, "url": href})
    return categories


def _find_category_heading(soup: BeautifulSoup) -> str:
    for heading in soup.select("h3, h2, h1"):
        text = normalize_space(heading.get_text(" ", strip=True))
        normalized = slugify(text)
        if normalized and normalized not in {slugify(item) for item in GENERIC_CATEGORY_TEXTS}:
            return text
    return ""


def _find_subtopic(anchor) -> str:
    for previous in anchor.find_all_previous(["h1", "h2", "h3", "h4", "h5", "h6"]):
        text = normalize_space(previous.get_text(" ", strip=True))
        normalized = slugify(text)
        if not normalized:
            continue
        if normalized in {slugify(item) for item in GENERIC_CATEGORY_TEXTS}:
            continue
        if text.upper() == text and len(text) > 3:
            continue
        return text
    return ""


def parse_category_page(
    html: str,
    *,
    category_url: str,
    category_key: str,
    category_label: str,
) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    category_heading = _find_category_heading(soup) or category_label
    items: list[dict[str, Any]] = []
    seen_doc_ids: set[str] = set()

    for anchor in soup.select('a[href*="kararlarbilgibankasi.anayasa.gov.tr/BB/"]'):
        decision_url = urljoin(category_url, anchor.get("href", "").strip())
        match = re.search(r"/BB/(\d{4})/(\d+)", decision_url)
        if not match:
            continue
        year, number = match.groups()
        doc_id = f"aym_bb_{year}_{number}"
        if doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc_id)
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "application_year": year,
                "application_number": number,
                "application_no": f"{year}/{number}",
                "category": category_key,
                "category_label": category_heading,
                "subtopic": _find_subtopic(anchor),
                "source_url": category_url,
                "download_url": decision_url,
                "record_type": "json",
                "title": f"AYM Bireysel Basvuru {year}/{number}",
            }
        )
    return items


def _extract_kv_rows(table) -> dict[str, str]:
    payload: dict[str, str] = {}
    for row in table.find_all("tr"):
        cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in row.find_all(["th", "td"])]
        if len(cells) < 2:
            continue
        key = cells[0]
        value = normalize_space(" ".join(cells[1:]).replace("Kopyala", ""))
        if key and value:
            payload[key] = value
    return payload


def _pick_first(payload: dict[str, str], *keys: str) -> str:
    for key in keys:
        if payload.get(key):
            return payload[key]
    return ""


def _extract_panel_table(table) -> dict[str, Any]:
    panel: list[dict[str, str]] = []
    applicants: list[str] = []
    counsels: list[str] = []
    rapporteurs: list[str] = []

    current_role = ""
    for row in table.find_all("tr"):
        cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in row.find_all(["th", "td"])]
        if not cells:
            continue
        role = cells[0] if cells[0] not in {"", ":"} else current_role
        values = [cell for cell in cells[1:] if cell and cell != ":"]
        current_role = role or current_role
        if not current_role or not values:
            continue
        value = values[-1]
        panel.append({"role": current_role, "name": value})
        role_key = slugify(current_role)
        if role_key.startswith("basvurucu"):
            applicants.append(value)
        elif role_key.startswith("vekili") or role_key.startswith("vekilleri"):
            counsels.append(value)
        elif "raportor" in role_key:
            rapporteurs.append(value)

    return {
        "panel": panel,
        "applicants": applicants,
        "counsels": counsels,
        "rapporteurs": rapporteurs,
    }


def _extract_review_results(table) -> list[dict[str, str]]:
    rows = []
    headers: list[str] = []
    for index, row in enumerate(table.find_all("tr")):
        cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in row.find_all(["th", "td"])]
        if not cells:
            continue
        if index == 0:
            headers = cells
            continue
        payload = dict(zip(headers, cells))
        if payload:
            rows.append(payload)
    return rows


def _extract_pdf_url(soup: BeautifulSoup, *, application_no: str) -> str:
    for anchor in soup.select("a[href]"):
        href = normalize_space(anchor.get("href", ""))
        if href.lower().endswith(".pdf"):
            return urljoin(DECISION_BASE_URL, href)
    if application_no:
        return f"{DECISION_BASE_URL}/Basvurular/tr/pdf/{application_no.replace('/', '-')}.pdf"
    return ""


def _extract_decision_text(soup: BeautifulSoup) -> list[str]:
    paragraphs: list[str] = []
    started = False
    for paragraph in soup.find_all("p"):
        text = normalize_space(paragraph.get_text(" ", strip=True))
        if not text:
            continue
        if text in NOISE_PARAGRAPHS:
            continue
        if re.match(r"^[IVXLCDM]+\.\s", text) or re.match(r"^\d+\.\s", text):
            started = True
        if not started:
            continue
        paragraphs.append(text)
    return paragraphs


def parse_detail_page(html: str, *, decision_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")

    cover_lines = []
    if tables:
        for row in tables[0].find_all("tr"):
            line = normalize_space(row.get_text(" ", strip=True))
            if line:
                cover_lines.append(line)

    panel_payload = _extract_panel_table(tables[1]) if len(tables) > 1 else {"panel": [], "applicants": [], "counsels": [], "rapporteurs": []}
    summary = _extract_kv_rows(tables[2]) if len(tables) > 2 else {}
    review_results = _extract_review_results(tables[3]) if len(tables) > 3 else []

    application_no = _pick_first(summary, "Başvuru No", "Basvuru No")
    application_name = _pick_first(summary, "Başvuru Adı", "Basvuru Adi")
    decision_date_raw = _pick_first(summary, "Karar Tarihi")

    decision_paragraphs = _extract_decision_text(soup)
    section_headings = [text for text in decision_paragraphs if re.match(r"^[IVXLCDM]+\.\s", text)]

    title_line = ""
    for line in cover_lines:
        if "BASVURUSU" in to_ascii_key(line).upper():
            title_line = line
            break
    if not title_line:
        title_line = application_name or "AYM Bireysel Basvuru Karari"

    return {
        "decision_url": decision_url,
        "title_line": title_line,
        "cover_lines": cover_lines,
        "decision_type": _pick_first(summary, "Karar Türü (Başvuru Sonucu)", "Karar Turu (Basvuru Sonucu)"),
        "citation": _pick_first(summary, "Künye", "Kunye"),
        "application_name": application_name,
        "application_no": application_no,
        "application_date": tr_date_to_iso(_pick_first(summary, "Başvuru Tarihi", "Basvuru Tarihi")),
        "decision_date": tr_date_to_iso(decision_date_raw),
        "decision_date_raw": decision_date_raw,
        "chamber": _pick_first(summary, "Kararı Veren Birim", "Karari Veren Birim"),
        "official_gazette": _pick_first(summary, "Resmi Gazete Tarihi - Sayısı", "Resmi Gazete Tarihi - Sayisi"),
        "press_release": _pick_first(summary, "Basın Duyurusu", "Basin Duyurusu"),
        "pdf_url": _extract_pdf_url(soup, application_no=application_no),
        "panel": panel_payload["panel"],
        "applicants": panel_payload["applicants"],
        "counsels": panel_payload["counsels"],
        "rapporteurs": panel_payload["rapporteurs"],
        "review_results": review_results,
        "section_headings": section_headings,
        "decision_paragraphs": decision_paragraphs,
        "decision_text": "\n\n".join(decision_paragraphs),
        "decision_text_length": len("\n\n".join(decision_paragraphs)),
    }


def collect_all_items(*, category_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], list[dict[str, str]], set[str]]:
    index_html = fetch_html(INDEX_URL)
    categories = parse_index_page(index_html)
    if category_filter:
        categories = [item for item in categories if item["key"] == category_filter]

    discovered: list[dict[str, Any]] = []
    failed_categories: set[str] = set()
    processed_categories: list[dict[str, str]] = []

    for category in categories:
        try:
            time.sleep(PAGE_DELAY)
            category_html = fetch_html(category["url"])
            items = parse_category_page(
                category_html,
                category_url=category["url"],
                category_key=category["key"],
                category_label=category["label"],
            )
            discovered.extend(items)
            processed_categories.append(category)
        except Exception as exc:
            failed_categories.add(category["key"])
            log.error("AYM category fetch failed: %s | %s", category["key"], exc)
            write_error_event(
                {
                    "source": "aym_bireysel_emsal",
                    "code": "category_fetch_failed",
                    "category": category["key"],
                    "message": str(exc),
                }
            )
        if limit and len(discovered) >= limit:
            discovered = discovered[:limit]
            break

    return discovered, processed_categories, failed_categories


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    artifact_name = f"bb__{item['application_year']}_{item['application_number']}.json"

    if checkpoint.is_done(doc_id) and meta_path.exists():
        return {"status": "skip", "had_artifact": False, "item": item, "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(OUT_DIR / artifact_name),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    time.sleep(DOC_DELAY)
    detail_html = fetch_html(item["download_url"])
    detail_meta = parse_detail_page(detail_html, decision_url=item["download_url"])

    artifact_payload = dict(item)
    artifact_payload.update(detail_meta)

    final_path = OUT_DIR / artifact_name
    temp_path = OUT_DIR / f"{artifact_name}.download"
    atomic_write_json(temp_path, artifact_payload)
    hash_result = hash_registry.check_and_register(temp_path, doc_id, "aym_bireysel_emsal", path_hint=str(final_path))
    if hash_result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        saved_path = str(final_path)
        artifact_status = "duplicate"
        bytes_written = 0
    else:
        temp_path.replace(final_path)
        saved_path = str(final_path)
        artifact_status = "downloaded"
        bytes_written = final_path.stat().st_size

    metadata = dict(item)
    metadata.update(detail_meta)
    metadata.update(
        {
            "saved_path": saved_path,
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": ".json",
        }
    )
    atomic_write_json(meta_path, metadata)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": bytes_written}


def build_coverage(*, items: list[dict[str, Any]], results: list[dict[str, Any]], failed_categories: set[str]) -> list[CoverageEntry]:
    coverage_entries: list[CoverageEntry] = []
    grouped_items: dict[str, list[dict[str, Any]]] = {}
    grouped_results: dict[str, list[dict[str, Any]]] = {}

    for item in items:
        grouped_items.setdefault(item["category"], []).append(item)
    for result in results:
        item = result.get("item")
        if not item:
            continue
        grouped_results.setdefault(item["category"], []).append(result)

    all_categories = sorted(set(grouped_items) | set(failed_categories))
    for category in all_categories:
        category_items = grouped_items.get(category, [])
        category_results = grouped_results.get(category, [])
        coverage_entries.append(
            CoverageEntry(
                source_key=f"aym_bireysel_emsal:{category}",
                source_label=f"AYM bireysel emsal {category}",
                expected_count=len(category_items),
                parsed_count=len(category_items),
                ok=sum(1 for result in category_results if result["status"] == "downloaded"),
                skip=sum(1 for result in category_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in category_results if result["status"] == "duplicate"),
                fail=sum(1 for result in category_results if result["status"] == "error"),
                has_failures=category in failed_categories or any(result["status"] == "error" for result in category_results),
                extra={"category": category, "document_count": len(category_items)},
            )
        )

    return coverage_entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.category])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="AYM bireysel basvuru emsal karar indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact yazmadan metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--category", default="", help="Sadece belirli kategori slug'ini isle")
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
        source="aym_bireysel_emsal",
        unit_key="aym_bireysel_emsal",
        unit_label="AYM Bireysel Basvuru Emsal Kararlari",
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

    terminal.info("listeleme basladi", workers=args.workers, dry_run=args.dry_run, limit=args.limit or 0, category=args.category or "tumu")
    discovered, processed_categories, failed_categories = collect_all_items(category_filter=args.category, limit=args.limit)
    terminal.info(
        "listeleme tamamlandi",
        bulunan=len(discovered),
        kategori=len(processed_categories),
        basarisiz=len(failed_categories),
    )

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("AYM emsal karari islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "aym_bireysel_emsal", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress("kararlar", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item
                for item in discovered
            }
            completed = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("AYM emsal karari islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "aym_bireysel_emsal", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("kararlar", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(items=discovered, results=results, failed_categories=failed_categories):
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
            "subtopic": item.get("subtopic", ""),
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
            removed_registry.record_removed(
                entry["doc_id"],
                source="aym_bireysel_emsal",
                unit_key="aym_bireysel_emsal",
                unit_label="AYM Bireysel Basvuru Emsal Kararlari",
                title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"],
                source="aym_bireysel_emsal",
                unit_key="aym_bireysel_emsal",
                unit_label="AYM Bireysel Basvuru Emsal Kararlari",
                title=entry.get("title", ""),
            )
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="aym_bireysel_emsal",
            manifest_scope="global",
            unit_type="document",
            manifests=[
                {
                    "unit_key": "aym_bireysel_emsal",
                    "unit_label": "AYM Bireysel Basvuru Emsal Kararlari",
                    "document_count": len(manifest_entries),
                    "documents": manifest_entries,
                }
            ],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "aym_bireysel_emsal",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_categories) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run, "category": args.category or None},
            "scope": {
                "unit_type": "category",
                "units_total": len(processed_categories) + len(failed_categories),
                "units_processed": len(processed_categories),
                "units_failed": len(failed_categories),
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
