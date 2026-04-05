#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse, parse_qs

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
    atomic_write_bytes,
    atomic_write_json,
    build_manifest_index,
    build_session,
    ensure_jsonl_artifact,
    get_thread_session,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://www.rekabet.gov.tr"
LIST_URL = BASE_URL + "/tr/Kararlar"
PDF_URL = BASE_URL + "/Karar?kararId={karar_id}"

OUT_DIR = Path("data/raw/rekabet_kurumu_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_rekabet.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_rekabet.json")
COVERAGE_REPORT_FILE = Path("data/registry/rekabet_coverage_report.json")
LOG_FILE = Path("logs/scrapers/rekabet_kurumu_kararlari.log")

MAX_WORKERS = int(os.getenv("REKABET_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("REKABET_TIMEOUT", "30"))
PAGE_DELAY = float(os.getenv("REKABET_PAGE_DELAY", "0.25"))
PDF_DELAY = float(os.getenv("REKABET_PDF_DELAY", "0.1"))

_thread_local = threading.local()

log = setup_logger(
    __name__,
    log_file=LOG_FILE,
    level=logging.INFO,
)


def get_session() -> requests.Session:
    return get_thread_session(
        "rekabet_kararlari",
        builder=lambda: build_session(
            headers={
                "User-Agent": "Mozilla/5.0",
                "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
                "Referer": LIST_URL,
            }
        ),
    )


def slugify(value: str) -> str:
    normalized = value.lower().strip()
    normalized = normalized.replace("ı", "i").replace("ğ", "g").replace("ü", "u")
    normalized = normalized.replace("ş", "s").replace("ö", "o").replace("ç", "c")
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:80] or "karar"


def parse_total_pages(soup: BeautifulSoup) -> int:
    pages = {1}
    for anchor in soup.select('a[href*="/tr/Kararlar?page="]'):
        href = anchor.get("href", "")
        match = re.search(r"[?&]page=(\d+)", href)
        if match:
            pages.add(int(match.group(1)))
    return max(pages)


def parse_list_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for table in soup.select("table.equalDivide"):
        data_rows = [row for row in table.select("tr") if row.select("td")]
        if len(data_rows) < 3:
            continue

        first_row_cells = data_rows[0].select("td")
        second_row_cells = data_rows[1].select("td")
        summary_link = data_rows[2].select_one('a[href*="/Karar?kararId="]')
        dava_link = data_rows[0].select_one('a[href*="/tr/KararlaIlgiliDavalar?kararId="]')

        if len(first_row_cells) < 2 or len(second_row_cells) < 2 or summary_link is None:
            continue

        pdf_href = summary_link.get("href", "")
        karar_id = parse_qs(urlparse(pdf_href).query).get("kararId", [None])[0]
        if not karar_id:
            continue

        summary = summary_link.get_text(" ", strip=True)
        if not summary:
            continue

        items.append(
            {
                "karar_id": karar_id,
                "yayinlanma_tarihi": first_row_cells[0].get_text(" ", strip=True),
                "karar_sayisi": first_row_cells[1].get_text(" ", strip=True),
                "karar_tarihi": second_row_cells[0].get_text(" ", strip=True),
                "karar_turu": second_row_cells[1].get_text(" ", strip=True),
                "summary": summary,
                "pdf_url": urljoin(BASE_URL, pdf_href),
                "davalar_url": urljoin(BASE_URL, dava_link.get("href")) if dava_link else "",
            }
        )
    return items


def fetch_page(page: int) -> tuple[int, int, list[dict[str, Any]]]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        LIST_URL,
        params={"page": page},
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    total_pages = parse_total_pages(soup)
    items = parse_list_page(response.text)
    return total_pages, len(items), items


def download_pdf(item: dict[str, Any], pdf_path: Path, hash_registry: HashRegistry) -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        item["pdf_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
        stream=False,
    )
    response.raise_for_status()
    if "pdf" not in (response.headers.get("Content-Type", "").lower()):
        raise ValueError(f"Unexpected content type: {response.headers.get('Content-Type')}")
    atomic_write_bytes(pdf_path, response.content)
    result = hash_registry.check_and_register(
        pdf_path,
        item["karar_id"],
        "rekabet",
        path_hint=str(pdf_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        return "duplicate"
    return "downloaded"


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    karar_id = item["karar_id"]
    safe_name = slugify(item["karar_sayisi"])
    pdf_path = OUT_DIR / f"{safe_name}__{karar_id}.pdf"
    meta_path = OUT_DIR / f"meta_{karar_id}.json"

    if checkpoint.is_done(karar_id) and pdf_path.exists() and meta_path.exists():
        return {"status": "skip", "had_artifact": True, "item": item, "pdf_path": str(pdf_path)}

    if dry_run:
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(pdf_path),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(karar_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "pdf_path": str(pdf_path)}

    time.sleep(PDF_DELAY)
    pdf_status = download_pdf(item, pdf_path, hash_registry)
    payload = dict(item)
    payload.update(
        {
            "saved_path": str(pdf_path),
            "saved_at": datetime.now().isoformat(),
            "pdf_status": pdf_status,
        }
    )
    atomic_write_json(meta_path, payload)
    checkpoint.mark(karar_id, had_artifact=pdf_status == "downloaded")
    return {"status": pdf_status, "had_artifact": pdf_status == "downloaded", "item": item, "pdf_path": str(pdf_path)}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rekabet Kurumu karar indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N karari isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel indirme thread sayisi")
    parser.add_argument("--dry-run", action="store_true", help="PDF indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    return parser.parse_args()


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=25)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=25)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="pages")

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()

    total_pages, _, first_page_items = fetch_page(1)
    page_to_items: dict[int, list[dict[str, Any]]] = {1: first_page_items}
    discovered: list[dict[str, Any]] = list(first_page_items)
    coverage_report.add(
        CoverageEntry(
            source_key="rekabet:page:1",
            source_label="Rekabet page 1",
            expected_count=len(first_page_items),
            parsed_count=len(first_page_items),
            ok=0,
            skip=0,
            fail=0,
        )
    )

    log.info("Rekabet listesi: toplam sayfa=%s | ilk sayfa=%s karar", total_pages, len(first_page_items))

    for page in range(2, total_pages + 1):
        if args.limit and len(discovered) >= args.limit:
            break
        time.sleep(PAGE_DELAY)
        try:
            _, _, items = fetch_page(page)
        except Exception as exc:
            log.warning("Sayfa okunamadi: %s | %s", page, exc)
            coverage_report.add(
                CoverageEntry(
                    source_key=f"rekabet:page:{page}",
                    source_label=f"Rekabet page {page}",
                    expected_count=0,
                    parsed_count=0,
                    fail=1,
                    has_failures=True,
                )
            )
            continue
        page_to_items[page] = items
        discovered.extend(items)
        coverage_report.add(
            CoverageEntry(
                source_key=f"rekabet:page:{page}",
                source_label=f"Rekabet page {page}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=0,
                skip=0,
                fail=0,
            )
        )

    if args.limit:
        discovered = discovered[: args.limit]

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for item in discovered:
            results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(
                    process_item,
                    item,
                    checkpoint=checkpoint,
                    hash_registry=hash_registry,
                    dry_run=args.dry_run,
                ): item
                for item in discovered
            }
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as exc:
                    item = futures[future]
                    log.error("Karar islenemedi: %s | %s", item["karar_id"], exc)
                    results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": ""})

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
            "item_id": item["karar_id"],
            "title": item["summary"][:160],
            "karar_sayisi": item["karar_sayisi"],
            "karar_tarihi": item["karar_tarihi"],
            "path": f"meta_{item['karar_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="rekabet",
            manifest_scope="global",
            unit_type="decision",
            manifests=[
                {
                    "unit_key": "rekabet",
                    "unit_label": "Rekabet Kurumu Kararlari",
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
            "source": "rekabet",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if failed else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run},
            "scope": {
                "unit_type": "page",
                "units_total": total_pages,
                "units_processed": len(page_to_items),
                "units_failed": sum(1 for entry in coverage_report.entries() if entry.has_failures),
            },
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "bytes_written": sum(Path(result["pdf_path"]).stat().st_size for result in results if result["pdf_path"] and Path(result["pdf_path"]).exists()),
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
            },
        },
    )

    log.info(
        "Rekabet tamamlandi | karar=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s",
        len(discovered),
        downloaded_ok,
        skipped,
        duplicates,
        failed,
        dry_run_count,
    )


if __name__ == "__main__":
    main()
