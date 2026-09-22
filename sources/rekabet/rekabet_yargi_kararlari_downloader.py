#!/usr/bin/env python3
"""Rekabet Kurumu dava ve mahkeme karari (safahat) indirici."""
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


BASE_URL = "https://www.rekabet.gov.tr"
SEED_SOURCES: list[dict[str, str]] = [
    {
        "key": "dava",
        "label": "Rekabet Kurumu Dava Arama",
        "page_url": BASE_URL + "/tr/Davalar",
    },
    {
        "key": "safahat",
        "label": "Rekabet Kurumu Mahkeme Karari Arama",
        "page_url": BASE_URL + "/tr/Safahatlar",
    },
]

OUT_DIR = Path("data/raw/kararlar/rekabet_yargi")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_rekabet_yargi.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_rekabet_yargi.json")
COVERAGE_REPORT_FILE = Path("data/registry/rekabet_yargi_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/rekabet_yargi_manifest_state.json")
LOG_FILE = Path("logs/scrapers/rekabet_yargi_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"

MAX_WORKERS = int(os.getenv("REKABET_YARGI_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("REKABET_YARGI_TIMEOUT", "30"))
PAGE_DELAY = float(os.getenv("REKABET_YARGI_PAGE_DELAY", "0.25"))
DOC_DELAY = float(os.getenv("REKABET_YARGI_DOC_DELAY", "0.1"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("rekabet_yargi", throttle_seconds=0.4)


def get_session() -> requests.Session:
    return get_thread_session(
        "rekabet_yargi_kararlari",
        builder=lambda: build_session(
            base_url=BASE_URL,
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                "Referer": BASE_URL + "/tr/Kararlar",
            },
        ),
    )


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def slugify(value: str) -> str:
    normalized = normalize_space(value).lower()
    normalized = normalized.replace("ı", "i").replace("ğ", "g").replace("ü", "u")
    normalized = normalized.replace("ş", "s").replace("ö", "o").replace("ç", "c")
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:100] or "kayit"


def tr_date_to_iso(value: str) -> str:
    raw = value.strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw)
    if not match:
        return raw
    day, month, year = match.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def parse_total_pages(soup: BeautifulSoup) -> int:
    pages = {1}
    for anchor in soup.select('a[href*="page="]'):
        href = anchor.get("href", "")
        match = re.search(r"[?&]page=(\d+)", href)
        if match:
            pages.add(int(match.group(1)))
    return max(pages)


def fetch_page(url: str, *, page: int) -> tuple[int, str]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        url,
        params={"page": str(page)} if page > 1 else None,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    return parse_total_pages(soup), response.text


def _parse_inline_field(text: str, label: str) -> str:
    match = re.search(rf"{re.escape(label)}\s*:\s*(.+)", text)
    return normalize_space(match.group(1)) if match else ""


def parse_dava_list_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for table in soup.select("table.table.yantablo1"):
        rows = table.select("tr")
        if len(rows) < 2:
            continue
        first_cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in rows[0].select("td")]
        detail_anchor = rows[1].select_one('a[href*="DavaDetay?davaId="]')
        if len(first_cells) < 3 or detail_anchor is None:
            continue
        dava_url = urljoin(BASE_URL + "/", detail_anchor.get("href", "").strip())
        dava_id = parse_qs(urlparse(dava_url).query).get("davaId", [""])[0]
        if not dava_id:
            continue
        title = normalize_space(detail_anchor.get_text(" ", strip=True))
        item = {
            "item_id": f"rekabet_dava_{dava_id}",
            "doc_id": f"rekabet_dava_{dava_id}",
            "category": "dava",
            "category_label": "Rekabet Dava Arama",
            "record_type": "json",
            "title": title,
            "davaci": _parse_inline_field(first_cells[0], "Davacı"),
            "dava_esas_no": _parse_inline_field(first_cells[1], "Dava Esas No"),
            "mahkeme": _parse_inline_field(first_cells[2], "Mahkeme"),
            "dava_id": dava_id,
            "detail_url": dava_url,
            "source_url": BASE_URL + "/tr/Davalar",
        }
        items.append(item)
    return items


def parse_safahat_list_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for table in soup.select("table.equalDivide"):
        rows = table.select("tr")
        if len(rows) < 3:
            continue
        top_cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in rows[0].select("td")]
        mid_cells = [normalize_space(cell.get_text(" ", strip=True)) for cell in rows[1].select("td")]
        title_anchor = rows[2].select_one('a[href*="/Safahat?safahatId="]')
        dava_anchor = rows[2].select_one('a[href*="/tr/DavaDetay?davaId="]')
        if len(top_cells) < 2 or len(mid_cells) < 2 or title_anchor is None:
            continue
        pdf_url = urljoin(BASE_URL, title_anchor.get("href", "").strip())
        safahat_id = parse_qs(urlparse(pdf_url).query).get("safahatId", [""])[0]
        if not safahat_id:
            continue
        title = normalize_space(title_anchor.get_text(" ", strip=True))
        items.append(
            {
                "item_id": f"rekabet_safahat_{safahat_id}",
                "doc_id": f"rekabet_safahat_{safahat_id}",
                "category": "safahat",
                "category_label": "Rekabet Mahkeme Karari Arama",
                "record_type": "pdf",
                "title": title,
                "safahat_esas_no": _parse_inline_field(top_cells[0], "Safahat Esas No"),
                "yayinlanma_tarihi": _parse_inline_field(top_cells[1], "Yayımlanma Tarihi"),
                "yayinlanma_tarihi_iso": tr_date_to_iso(_parse_inline_field(top_cells[1], "Yayımlanma Tarihi")),
                "safahat_karar_no": _parse_inline_field(mid_cells[0], "Safahat Karar No"),
                "karar_tarihi": _parse_inline_field(mid_cells[1], "Karar Tarihi"),
                "karar_tarihi_iso": tr_date_to_iso(_parse_inline_field(mid_cells[1], "Karar Tarihi")),
                "safahat_id": safahat_id,
                "download_url": pdf_url,
                "dava_detail_url": urljoin(BASE_URL, dava_anchor.get("href", "").strip()) if dava_anchor else "",
                "source_url": BASE_URL + "/tr/Safahatlar",
            }
        )
    return items


def parse_dava_detail_page(html: str, *, detail_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    tables = soup.find_all("table")

    board_decision: dict[str, str] = {}
    stages: list[dict[str, str]] = []

    if tables:
        first_rows = [[normalize_space(cell.get_text(" ", strip=True)) for cell in row.select("td")] for row in tables[0].select("tr")]
        flattened = [cell for row in first_rows for cell in row if cell]
        board_decision = {
            "kurul_karar_no": _parse_inline_field(flattened[0], "Kurul Karar No") if len(flattened) > 0 else "",
            "kurul_karar_turu": _parse_inline_field(flattened[1], "Kurul Karar Türü") if len(flattened) > 1 else "",
            "kurul_karar_tarihi": _parse_inline_field(flattened[2], "Kurul Karar Tarihi") if len(flattened) > 2 else "",
            "kurul_karar_tarihi_iso": tr_date_to_iso(_parse_inline_field(flattened[2], "Kurul Karar Tarihi")) if len(flattened) > 2 else "",
            "kurul_karar_ozeti": flattened[3] if len(flattened) > 3 else "",
        }

    for table in tables[1:]:
        rows = [[normalize_space(cell.get_text(" ", strip=True)) for cell in row.select("td")] for row in table.select("tr")]
        flattened = [cell for row in rows for cell in row if cell]
        if not flattened:
            continue
        stages.append(
            {
                "dava_esas_no": _parse_inline_field(flattened[0], "Dava Esas No"),
                "mahkeme": _parse_inline_field(flattened[1], "Mahkeme") or _parse_inline_field(flattened[3] if len(flattened) > 3 else "", "Mahkeme"),
                "karar_tarihi": _parse_inline_field(flattened[1] if len(flattened) > 1 else "", "Karar Tarihi"),
                "karar_tarihi_iso": tr_date_to_iso(_parse_inline_field(flattened[1] if len(flattened) > 1 else "", "Karar Tarihi")),
                "karar_tipi": _parse_inline_field(flattened[4] if len(flattened) > 4 else "", "Karar Tipi"),
                "safahat_esas_no": _parse_inline_field(flattened[5] if len(flattened) > 5 else "", "Safahat Esas No"),
                "safahat_karar_no": _parse_inline_field(flattened[2] if len(flattened) > 2 else "", "Safahat Karar No"),
                "title": flattened[-1],
            }
        )

    return {
        "detail_url": detail_url,
        "board_decision": board_decision,
        "stages": stages,
        "stage_count": len(stages),
    }


def collect_all_items(*, category_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], dict[str, int], set[str]]:
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_categories: set[str] = set()
    category_counts: dict[str, int] = {}

    for source in SEED_SOURCES:
        if category_filter and source["key"] != category_filter:
            continue
        try:
            total_pages, html = fetch_page(source["page_url"], page=1)
        except Exception as exc:
            log.error("Rekabet yargi list fetch failed: %s | %s", source["key"], exc)
            failed_categories.add(source["key"])
            continue

        parser = parse_dava_list_page if source["key"] == "dava" else parse_safahat_list_page
        first_items = parser(html)
        page_to_items = first_items
        for item in page_to_items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered_ids.add(item["doc_id"])
            discovered.append(item)
            category_counts[source["key"]] = category_counts.get(source["key"], 0) + 1
            if limit and len(discovered) >= limit:
                return discovered, category_counts, failed_categories

        for page in range(2, total_pages + 1):
            time.sleep(PAGE_DELAY)
            try:
                _, html = fetch_page(source["page_url"], page=page)
            except Exception as exc:
                log.warning("Rekabet yargi page fetch failed: %s page=%s | %s", source["key"], page, exc)
                failed_categories.add(source["key"])
                break
            for item in parser(html):
                if item["doc_id"] in discovered_ids:
                    continue
                discovered_ids.add(item["doc_id"])
                discovered.append(item)
                category_counts[source["key"]] = category_counts.get(source["key"], 0) + 1
                if limit and len(discovered) >= limit:
                    return discovered, category_counts, failed_categories
            terminal.progress("listeleme", current=page, total=total_pages, kategori=source["key"], discovered=len(discovered))

    return discovered, category_counts, failed_categories


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    meta_path = metadata_json_path(OUT_DIR, doc_id)

    if checkpoint.is_done(doc_id) and meta_path.exists():
        return {"status": "skip", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_stem = f"{item['category']}__{slugify(item.get('title') or doc_id)}"

    if dry_run:
        payload = dict(item)
        payload.update({"saved_path": str(OUT_DIR / artifact_stem), "saved_at": datetime.now().isoformat(), "dry_run": True})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    if item["category"] == "dava":
        time.sleep(DOC_DELAY)
        session = get_session()
        response = request_with_retry(
            session,
            "GET",
            item["detail_url"],
            timeout=REQUEST_TIMEOUT,
            max_retries=3,
            backoff_base=0.75,
            retry_statuses={429, 500, 502, 503, 504},
        )
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding or "utf-8"
        detail_payload = dict(item)
        detail_payload.update(parse_dava_detail_page(response.text, detail_url=item["detail_url"]))
        final_path = OUT_DIR / f"{artifact_stem}.json"
        temp_path = OUT_DIR / f"{artifact_stem}.json.download"
        atomic_write_json(temp_path, detail_payload)
        result = hash_registry.check_and_register(temp_path, doc_id, "rekabet_yargi", path_hint=str(final_path))
        if result["status"] == "duplicate":
            temp_path.unlink(missing_ok=True)
            artifact_status = "duplicate"
            bytes_written = 0
        else:
            temp_path.replace(final_path)
            artifact_status = "downloaded"
            bytes_written = final_path.stat().st_size
        payload = dict(detail_payload)
        payload.update({"saved_path": str(final_path), "saved_at": datetime.now().isoformat(), "artifact_status": artifact_status, "saved_extension": ".json"})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
        return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": bytes_written}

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
    extension = detect_download_extension(content, response.headers.get("Content-Type", ""), item["download_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(temp_path, doc_id, "rekabet_yargi", path_hint=str(final_path), etag=response.headers.get("ETag"), last_modified=response.headers.get("Last-Modified"))
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        artifact_status = "duplicate"
        bytes_written = 0
    else:
        temp_path.replace(final_path)
        artifact_status = "downloaded"
        bytes_written = final_path.stat().st_size
    payload = dict(item)
    payload.update({"saved_path": str(final_path), "saved_at": datetime.now().isoformat(), "artifact_status": artifact_status, "saved_extension": extension})
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": bytes_written}


def build_coverage(*, category_counts: dict[str, int], results: list[dict[str, Any]], failed_categories: set[str]) -> list[CoverageEntry]:
    entries: list[CoverageEntry] = []
    for source in SEED_SOURCES:
        key = source["key"]
        page_results = [result for result in results if result.get("item", {}).get("category") == key]
        entries.append(
            CoverageEntry(
                source_key=f"rekabet_yargi:{key}",
                source_label=source["label"],
                expected_count=category_counts.get(key, 0),
                parsed_count=category_counts.get(key, 0),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=key in failed_categories or any(result["status"] == "error" for result in page_results),
                extra={"category": key, "document_count": category_counts.get(key, 0)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.category])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rekabet dava ve safahat indirici")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--category", default="", choices=["", "dava", "safahat"])
    return parser.parse_known_args()[0]


def main() -> None:
    args = parse_args()
    run_started_at = datetime.now()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "metadata").mkdir(parents=True, exist_ok=True)

    checkpoint = Checkpoint(CHECKPOINT_FILE)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE)
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="rekabet_yargi", unit_key="rekabet_yargi", unit_label="Rekabet Yargi Kararlari")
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

    terminal.info("listeleme basladi", kategori=args.category or "tumu", workers=args.workers, dry_run=args.dry_run, limit=args.limit or 0)
    discovered, category_counts, failed_categories = collect_all_items(category_filter=args.category, limit=args.limit)
    terminal.info("listeleme tamamlandi", bulunan=len(discovered), basarisiz=len(failed_categories))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Rekabet yargi kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "rekabet_yargi", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("Rekabet yargi kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "rekabet_yargi", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(category_counts=category_counts, results=results, failed_categories=failed_categories):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for result in results if result["status"] == "downloaded")
    skipped = sum(1 for result in results if result["status"] == "skip")
    duplicates = sum(1 for result in results if result["status"] == "duplicate")
    failed = sum(1 for result in results if result["status"] == "error")
    dry_run_count = sum(1 for result in results if result["status"] == "dry_run")

    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"][:220],
            "category": item["category"],
            "category_label": item["category_label"],
            "source_url": item.get("source_url", ""),
            "detail_url": item.get("detail_url", ""),
            "download_url": item.get("download_url", ""),
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(entry["doc_id"], source="rekabet_yargi", unit_key="rekabet_yargi", unit_label="Rekabet Yargi Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="rekabet_yargi", unit_key="rekabet_yargi", unit_label="Rekabet Yargi Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="rekabet_yargi",
            manifest_scope="global",
            unit_type="document",
            manifests=[{"unit_key": "rekabet_yargi", "unit_label": "Rekabet Yargi Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "rekabet_yargi",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_categories) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run, "category": args.category or None},
            "scope": {"unit_type": "category", "units_total": len(category_counts) + len(failed_categories), "units_processed": len(category_counts), "units_failed": len(failed_categories)},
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
        },
    )

    terminal.summary("calistirma tamamlandi", belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
