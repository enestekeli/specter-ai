#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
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
    detect_download_extension,
    HashRegistry,
    Manifest,
    metadata_json_path,
    RemovedRegistry,
    atomic_append_jsonl,
    atomic_write_bytes,
    atomic_write_json,
    build_manifest_index,
    build_session,
    ensure_jsonl_artifact,
    get_thread_session,
    setup_logger,
    TerminalReporter,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://www.rekabet.gov.tr"
LIST_URL = BASE_URL + "/tr/Kararlar"

OUT_DIR = Path("data/raw/rekabet_kurumu_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_rekabet.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_rekabet.json")
COVERAGE_REPORT_FILE = Path("data/registry/rekabet_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/rekabet_manifest_state.json")
LOG_FILE = Path("logs/scrapers/rekabet_kurumu_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("REKABET_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("REKABET_TIMEOUT", "30"))
PAGE_DELAY = float(os.getenv("REKABET_PAGE_DELAY", "0.25"))
PDF_DELAY = float(os.getenv("REKABET_PDF_DELAY", "0.1"))

KARAR_TURU_MAP = {
    "birlesme_devralma": "2fff0979-9f9d-42d7-8c2e-a30705889542",
    "diger": "dda8feaf-c919-405c-9da1-823f22b45ad9",
    "menfi_tespit_muafiyet": "95ccd210-5304-49c5-b9e0-8ee53c50d4e8",
    "ozellestirme": "e1f14505-842b-4af5-95d1-312d6de1a541",
    "rekabet_ihlali": "720614bf-efd1-4dca-9785-b98eb65f2677",
}

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("rekabet", throttle_seconds=0.4)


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


def tr_date_to_iso(value: str) -> str:
    raw = value.strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw)
    if not match:
        return raw
    day, month, year = match.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def parse_total_pages(soup: BeautifulSoup) -> int:
    pages = {1}
    for node in soup.select('a[href*="page="], a[data-page], button[data-page]'):
        candidate = node.get("href") or node.get("data-page") or ""
        match = re.search(r"(?:[?&]page=|^)(\d+)", candidate)
        if match:
            pages.add(int(match.group(1)))
    return max(pages)


def parse_list_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    for table in soup.select("table.equalDivide"):
        rows = [row for row in table.select("tr") if row.select("td")]
        if len(rows) < 3:
            continue

        first_row_cells = rows[0].select("td")
        second_row_cells = rows[1].select("td")
        summary_link = rows[2].select_one('a[href*="/Karar?kararId="]')
        dava_link = rows[0].select_one('a[href*="/tr/KararlaIlgiliDavalar?kararId="]')
        if len(first_row_cells) < 2 or len(second_row_cells) < 2 or summary_link is None:
            continue

        pdf_href = summary_link.get("href", "")
        karar_id = parse_qs(urlparse(pdf_href).query).get("kararId", [None])[0]
        if not karar_id:
            continue

        yayinlanma_tarihi = first_row_cells[0].get_text(" ", strip=True)
        karar_sayisi = first_row_cells[1].get_text(" ", strip=True)
        karar_tarihi = second_row_cells[0].get_text(" ", strip=True)
        karar_turu = second_row_cells[1].get_text(" ", strip=True)
        summary = summary_link.get_text(" ", strip=True)
        if not summary:
            continue

        items.append(
            {
                "karar_id": karar_id,
                "yayinlanma_tarihi": yayinlanma_tarihi,
                "yayinlanma_tarihi_iso": tr_date_to_iso(yayinlanma_tarihi),
                "karar_sayisi": karar_sayisi,
                "karar_tarihi": karar_tarihi,
                "karar_tarihi_iso": tr_date_to_iso(karar_tarihi),
                "karar_turu": karar_turu,
                "summary": summary,
                "pdf_url": urljoin(BASE_URL, pdf_href),
                "source_url": urljoin(BASE_URL, pdf_href),
                "davalar_url": urljoin(BASE_URL, dava_link.get("href")) if dava_link else "",
            }
        )
    return items


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any(
        [
            args.limit,
            args.dry_run,
            args.search,
            args.pdf_text,
            args.karar_turu,
            args.karar_turu_id,
            args.karar_sayisi,
            args.karar_tarihi,
            args.yayinlanma_tarihi,
        ]
    )


def dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        karar_id = str(item.get("karar_id", ""))
        if not karar_id or karar_id in seen_ids:
            continue
        seen_ids.add(karar_id)
        deduped.append(item)
    return deduped


def build_list_params(args: argparse.Namespace, *, page: int) -> dict[str, str]:
    params = {"page": str(page)}
    if args.search:
        params["sayfaAdi"] = args.search
    if args.yayinlanma_tarihi:
        params["YayinlanmaTarihi"] = args.yayinlanma_tarihi
    if args.pdf_text:
        params["PdfText"] = args.pdf_text
    if args.karar_sayisi:
        params["KararSayisi"] = args.karar_sayisi
    if args.karar_tarihi:
        params["KararTarihi"] = args.karar_tarihi
    karar_turu_id = args.karar_turu_id or KARAR_TURU_MAP.get(args.karar_turu or "", "")
    if karar_turu_id:
        params["KararTuruID"] = karar_turu_id
    return params


def fetch_page(page: int, *, args: argparse.Namespace) -> tuple[int, list[dict[str, Any]]]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        LIST_URL,
        params=build_list_params(args, page=page),
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    return parse_total_pages(soup), parse_list_page(response.text)


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def load_meta_status(meta_path: Path) -> str:
    if not meta_path.exists():
        return ""
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    return str(payload.get("pdf_status") or ("dry_run" if payload.get("dry_run") else ""))


def load_meta_payload(meta_path: Path) -> dict[str, Any]:
    if not meta_path.exists():
        return {}
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def find_existing_artifact(base_stem: str) -> Path | None:
    candidates = sorted(path for path in OUT_DIR.glob(f"{base_stem}.*") if path.is_file())
    return candidates[0] if candidates else None


def download_pdf(item: dict[str, Any], target_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        item["pdf_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    extension = detect_download_extension(response.content, response.headers.get("Content-Type", ""), item["pdf_url"])
    final_path = OUT_DIR / f"{target_stem}{extension}"
    temp_pdf_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_pdf_path, response.content)
    result = hash_registry.check_and_register(
        temp_pdf_path,
        item["karar_id"],
        "rekabet",
        path_hint=str(final_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        temp_pdf_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
            "saved_path": str(final_path),
            "saved_extension": extension,
            "content_type": response.headers.get("Content-Type"),
        }
    temp_pdf_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": len(response.content),
        "saved_path": str(final_path),
        "saved_extension": extension,
        "content_type": response.headers.get("Content-Type"),
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    karar_id = item["karar_id"]
    safe_name = slugify(item["karar_sayisi"])
    artifact_stem = f"{safe_name}__{karar_id}"
    existing_artifact = find_existing_artifact(artifact_stem)
    meta_path = metadata_json_path(OUT_DIR, karar_id)
    meta_payload = load_meta_payload(meta_path)
    previous_meta_status = str(meta_payload.get("pdf_status") or ("dry_run" if meta_payload.get("dry_run") else ""))
    saved_path = str(existing_artifact) if existing_artifact else str(meta_payload.get("saved_path", ""))

    if checkpoint.is_done(karar_id) and meta_path.exists() and (
        dry_run or existing_artifact is not None or previous_meta_status == "duplicate"
    ):
        return {
            "status": "skip",
            "had_artifact": existing_artifact is not None,
            "item": item,
            "pdf_path": saved_path,
            "bytes_written": 0,
        }

    if existing_artifact is not None and not dry_run:
        if not hash_registry.has_changed(existing_artifact, karar_id):
            payload = dict(item)
            payload.update(
                {
                    "saved_path": str(existing_artifact),
                    "saved_at": datetime.now().isoformat(),
                    "pdf_status": "existing",
                    "saved_extension": existing_artifact.suffix.lower(),
                }
            )
            atomic_write_json(meta_path, payload)
            checkpoint.mark(karar_id, had_artifact=True)
            return {"status": "skip", "had_artifact": True, "item": item, "pdf_path": str(existing_artifact), "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update({"saved_path": saved_path or str(OUT_DIR / f"{artifact_stem}.pdf"), "saved_at": datetime.now().isoformat(), "dry_run": True})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(karar_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "pdf_path": saved_path, "bytes_written": 0}

    time.sleep(PDF_DELAY)
    download_result = download_pdf(item, artifact_stem, hash_registry)
    pdf_status = str(download_result["status"])
    payload = dict(item)
    payload.update(
        {
            "saved_path": download_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "pdf_status": pdf_status,
            "saved_extension": download_result.get("saved_extension", ""),
            "content_type": download_result.get("content_type", ""),
        }
    )
    if pdf_status == "duplicate":
        payload["duplicate_of_item_id"] = download_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = download_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(karar_id, had_artifact=pdf_status == "downloaded")
    return {
        "status": pdf_status,
        "had_artifact": pdf_status == "downloaded",
        "item": item,
        "pdf_path": str(download_result.get("saved_path", "")),
        "bytes_written": int(download_result.get("bytes_written", 0)),
    }


def build_page_coverage(
    *,
    page_to_items: dict[int, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_pages: set[int],
) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["karar_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page in sorted(page_to_items):
        items = page_to_items[page]
        page_results = [result_by_item_id[item["karar_id"]] for item in items if item["karar_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"rekabet:page:{page}",
                source_label=f"Rekabet page {page}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=page in failed_pages or any(result["status"] == "error" for result in page_results),
                extra={"processed_count": len(page_results)},
            )
        )
    for page in sorted(failed_pages - set(page_to_items)):
        entries.append(
            CoverageEntry(
                source_key=f"rekabet:page:{page}",
                source_label=f"Rekabet page {page}",
                expected_count=0,
                parsed_count=0,
                fail=1,
                has_failures=True,
            )
        )
    return entries


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Rekabet Kurumu karar indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N karari isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel indirme thread sayisi")
    parser.add_argument("--dry-run", action="store_true", help="PDF indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--search", default="", help="Karar ozetinde metin filtresi")
    parser.add_argument("--pdf-text", default="", help="PDF metni icin arama filtresi")
    parser.add_argument("--karar-turu", choices=sorted(KARAR_TURU_MAP.keys()), default="", help="Bilinen karar turu filtresi")
    parser.add_argument("--karar-turu-id", default="", help="Ham KararTuruID UUID filtresi")
    parser.add_argument("--karar-sayisi", default="", help="Tam karar sayisi filtresi")
    parser.add_argument("--karar-tarihi", default="", help="Formattaki karar tarihi filtresi")
    parser.add_argument("--yayinlanma-tarihi", default="", help="Formattaki yayinlanma tarihi filtresi")
    return parser.parse_known_args()[0]


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=25)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=25)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="pages")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="rekabet",
        unit_key="rekabet",
        unit_label="Rekabet Kurumu Kararlari",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    total_pages, first_page_items = fetch_page(1, args=args)
    first_page_items = dedupe_items([{**item, "_page": 1} for item in first_page_items])
    page_to_items: dict[int, list[dict[str, Any]]] = {1: first_page_items}
    discovered = list(first_page_items)
    discovered_ids = {item["karar_id"] for item in discovered}
    failed_pages: set[int] = set()

    log.info("Rekabet listesi: toplam sayfa=%s | ilk sayfa=%s karar", total_pages, len(first_page_items))
    terminal.info("listeleme basladi", toplam_sayfa=total_pages, ilk_sayfa_kayit=len(first_page_items), workers=args.workers, dry_run=args.dry_run)

    for page in range(2, total_pages + 1):
        if args.limit and len(discovered) >= args.limit:
            break
        time.sleep(PAGE_DELAY)
        try:
            _, items = fetch_page(page, args=args)
        except Exception as exc:
            log.warning("Sayfa okunamadi: %s | %s", page, exc)
            write_error_event({"source": "rekabet", "code": "page_fetch_failed", "page": page, "message": str(exc)})
            failed_pages.add(page)
            continue
        page_items = dedupe_items([{**item, "_page": page} for item in items])
        page_to_items[page] = page_items
        for item in page_items:
            if item["karar_id"] in discovered_ids:
                continue
            discovered.append(item)
            discovered_ids.add(item["karar_id"])
        terminal.progress("listeleme", current=page, total=total_pages, discovered=len(discovered))

    if args.limit:
        discovered = discovered[: args.limit]

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Karar islenemedi: %s | %s", item["karar_id"], exc)
                write_error_event({"source": "rekabet", "code": "item_process_failed", "karar_id": item["karar_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": "", "bytes_written": 0})
            last_result = results[-1]
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=last_result["status"])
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
            completed_count = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("Karar islenemedi: %s | %s", item["karar_id"], exc)
                    write_error_event({"source": "rekabet", "code": "item_process_failed", "karar_id": item["karar_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": "", "bytes_written": 0})
                completed_count += 1
                terminal.progress("belgeler", current=completed_count, total=len(discovered), force=completed_count == len(discovered))

    for entry in build_page_coverage(page_to_items=page_to_items, results=results, failed_pages=failed_pages):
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
            "doc_id": item["karar_id"],
            "item_id": item["karar_id"],
            "title": item["summary"][:160],
            "karar_sayisi": item["karar_sayisi"],
            "karar_tarihi": item["karar_tarihi"],
            "karar_tarihi_iso": item["karar_tarihi_iso"],
            "karar_turu": item["karar_turu"],
            "source_url": item["source_url"],
            "pdf_url": item["pdf_url"],
            "path": f"metadata/meta_{item['karar_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(
                entry["doc_id"],
                source="rekabet",
                unit_key="rekabet",
                unit_label="Rekabet Kurumu Kararlari",
                title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"],
                source="rekabet",
                unit_key="rekabet",
                unit_label="Rekabet Kurumu Kararlari",
                title=entry.get("title", ""),
            )
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())
    else:
        diff = None

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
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
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "search": args.search or None,
                "pdf_text": args.pdf_text or None,
                "karar_turu": args.karar_turu or None,
                "karar_turu_id": args.karar_turu_id or None,
                "karar_sayisi": args.karar_sayisi or None,
                "karar_tarihi": args.karar_tarihi or None,
                "yayinlanma_tarihi": args.yayinlanma_tarihi or None,
            },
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
        "Rekabet tamamlandi | karar=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s removed=%s restored=%s",
        len(discovered),
        downloaded_ok,
        skipped,
        duplicates,
        failed,
        dry_run_count,
        removed_registry.removed_count if full_scope_run else 0,
        removed_registry.restored_count if full_scope_run else 0,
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
