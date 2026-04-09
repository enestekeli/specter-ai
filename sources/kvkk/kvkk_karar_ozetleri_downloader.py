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
from urllib.parse import urljoin, urlparse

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


BASE_URL = "https://www.kvkk.gov.tr"
LIST_URL = BASE_URL + "/Icerik/5406/kurul-karar-ozetleri"

OUT_DIR = Path("data/raw/kvkk_kurul_karar_ozetleri")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_kvkk.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_kvkk.json")
COVERAGE_REPORT_FILE = Path("data/registry/kvkk_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/kvkk_manifest_state.json")
LOG_FILE = Path("logs/scrapers/kvkk_kurul_karar_ozetleri.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("KVKK_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("KVKK_TIMEOUT", "30"))
PAGE_DELAY = float(os.getenv("KVKK_PAGE_DELAY", "0.15"))
DETAIL_DELAY = float(os.getenv("KVKK_DETAIL_DELAY", "0.05"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("kvkk", throttle_seconds=0.4)


def get_session() -> requests.Session:
    return get_thread_session(
        "kvkk_karar_ozetleri",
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
    normalized = normalized.translate(str.maketrans("ıüğşöçİÜĞŞÖÇ", "iugsocIUGSOC"))
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:80] or "karar"


def tr_date_to_iso(value: str) -> str:
    raw = value.strip()
    if not raw:
        return ""
    match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", raw)
    if not match:
        return raw
    day, month, year = match.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def content_id_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    parts = path.split("/")
    if len(parts) >= 2 and parts[-2].isdigit():
        return parts[-2]
    return slugify(path)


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
    seen_urls: set[str] = set()
    for link in soup.select("a[href]"):
        if link.get_text(" ", strip=True) != "Devamını Gör":
            continue
        detail_url = urljoin(BASE_URL, link.get("href", ""))
        if not detail_url or detail_url in seen_urls:
            continue
        seen_urls.add(detail_url)
        container = link.find_parent(["div", "article", "section"]) or link.parent
        title_node = container.select_one("h2") if container else None
        title = title_node.get_text(" ", strip=True) if title_node else ""
        if not title:
            previous_heading = link.find_previous("h2")
            title = previous_heading.get_text(" ", strip=True) if previous_heading else ""
        if not title:
            continue
        items.append(
            {
                "content_id": content_id_from_url(detail_url),
                "title": title,
                "detail_url": detail_url,
                "source_url": detail_url,
                "summary": title,
            }
        )
    return items


def normalize_label(value: str) -> str:
    raw = value.strip().lower()
    return raw.translate(str.maketrans("ıüğşöç", "iugsoc"))


def extract_article_text(container: BeautifulSoup) -> str:
    parts: list[str] = []
    for node in container.select("p, li"):
        text = node.get_text(" ", strip=True)
        if text:
            parts.append(text)
    return "\n".join(parts).strip()


def parse_detail_page(html: str, *, detail_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    container = soup.select_one(".news__detail-article")
    if container is None:
        raise ValueError("KVKK detail article container not found")

    title_node = container.select_one("h2")
    fields: dict[str, str] = {}
    for row in container.select("table tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.select("td")]
        if len(cells) >= 3:
            fields[normalize_label(cells[0])] = cells[2]

    pdf_url = ""
    for link in container.select('a[href*=".pdf"], a[href*="SharedFolderServer/CMSFiles/"]'):
        href = link.get("href", "")
        if "CMSFiles" in href or href.lower().endswith(".pdf"):
            pdf_url = urljoin(BASE_URL, href)
            break

    karar_tarihi = fields.get("karar tarihi", "")
    karar_no = fields.get("karar no", "")
    konu_ozeti = fields.get("konu ozeti", "")
    return {
        "content_id": content_id_from_url(detail_url),
        "title": title_node.get_text(" ", strip=True) if title_node else "",
        "karar_tarihi": karar_tarihi,
        "karar_tarihi_iso": tr_date_to_iso(karar_tarihi),
        "karar_no": karar_no,
        "konu_ozeti": konu_ozeti,
        "body_text": extract_article_text(container),
        "pdf_url": pdf_url,
        "detail_url": detail_url,
        "source_url": detail_url,
    }


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run])


def dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        content_id = str(item.get("content_id", ""))
        if not content_id or content_id in seen_ids:
            continue
        seen_ids.add(content_id)
        deduped.append(item)
    return deduped


def fetch_page(page: int) -> tuple[int, list[dict[str, Any]]]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        LIST_URL,
        params={"page": str(page)},
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    return parse_total_pages(soup), parse_list_page(response.text)


def fetch_detail(item: dict[str, Any]) -> dict[str, Any]:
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
    detail = parse_detail_page(response.text, detail_url=item["detail_url"])
    merged = dict(item)
    merged.update(detail)
    return merged


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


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


def download_resource(item: dict[str, Any], target_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    session = get_session()
    resource_url = item.get("pdf_url") or item["detail_url"]
    response = request_with_retry(
        session,
        "GET",
        resource_url,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    extension = detect_download_extension(response.content, response.headers.get("Content-Type", ""), resource_url)
    final_path = OUT_DIR / f"{target_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, response.content)
    result = hash_registry.check_and_register(
        temp_path,
        item["content_id"],
        "kvkk",
        path_hint=str(final_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
            "saved_path": str(final_path),
            "saved_extension": extension,
            "content_type": response.headers.get("Content-Type", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": len(response.content),
        "saved_path": str(final_path),
        "saved_extension": extension,
        "content_type": response.headers.get("Content-Type", ""),
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    content_id = item["content_id"]
    artifact_stem = f"{slugify(item.get('title') or content_id)}__{content_id}"
    meta_path = metadata_json_path(OUT_DIR, content_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_meta_status = str(meta_payload.get("resource_status") or ("dry_run" if meta_payload.get("dry_run") else ""))
    saved_path = str(existing_artifact) if existing_artifact else str(meta_payload.get("saved_path", ""))

    if checkpoint.is_done(content_id) and meta_path.exists() and (
        dry_run or existing_artifact is not None or previous_meta_status == "duplicate"
    ):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "pdf_path": saved_path, "bytes_written": 0}

    time.sleep(DETAIL_DELAY)
    resolved_item = fetch_detail(item)

    if existing_artifact is not None and not dry_run and not hash_registry.has_changed(existing_artifact, content_id):
        payload = dict(resolved_item)
        payload.update(
            {
                "saved_path": str(existing_artifact),
                "saved_at": datetime.now().isoformat(),
                "resource_status": "existing",
                "saved_extension": existing_artifact.suffix.lower(),
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(content_id, had_artifact=True)
        return {
            "status": "skip",
            "had_artifact": True,
            "item": item,
            "resolved_item": resolved_item,
            "pdf_path": str(existing_artifact),
            "bytes_written": 0,
        }

    if dry_run:
        payload = dict(resolved_item)
        payload.update(
            {
                "saved_path": saved_path or str(OUT_DIR / f"{artifact_stem}.html"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(content_id, had_artifact=False)
        return {
            "status": "dry_run",
            "had_artifact": False,
            "item": item,
            "resolved_item": resolved_item,
            "pdf_path": saved_path,
            "bytes_written": 0,
        }

    resource_result = download_resource(resolved_item, artifact_stem, hash_registry)
    resource_status = str(resource_result["status"])
    payload = dict(resolved_item)
    payload.update(
        {
            "saved_path": resource_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "resource_status": resource_status,
            "saved_extension": resource_result.get("saved_extension", ""),
            "content_type": resource_result.get("content_type", ""),
        }
    )
    if resource_status == "duplicate":
        payload["duplicate_of_item_id"] = resource_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = resource_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(content_id, had_artifact=resource_status == "downloaded")
    return {
        "status": resource_status,
        "had_artifact": resource_status == "downloaded",
        "item": item,
        "resolved_item": resolved_item,
        "pdf_path": str(resource_result.get("saved_path", "")),
        "bytes_written": int(resource_result.get("bytes_written", 0)),
    }


def build_page_coverage(
    *,
    page_to_items: dict[int, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_pages: set[int],
) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["content_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page in sorted(page_to_items):
        items = page_to_items[page]
        page_results = [result_by_item_id[item["content_id"]] for item in items if item["content_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"kvkk:page:{page}",
                source_label=f"KVKK page {page}",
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
                source_key=f"kvkk:page:{page}",
                source_label=f"KVKK page {page}",
                expected_count=0,
                parsed_count=0,
                fail=1,
                has_failures=True,
            )
        )
    return entries


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KVKK kurul karar ozetleri indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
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
        source="kvkk",
        unit_key="kvkk",
        unit_label="KVKK Kurul Karar Ozetleri",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    total_pages, first_page_items = fetch_page(1)
    first_page_items = dedupe_items([{**item, "_page": 1} for item in first_page_items])
    page_to_items: dict[int, list[dict[str, Any]]] = {1: first_page_items}
    discovered = list(first_page_items)
    discovered_ids = {item["content_id"] for item in discovered}
    failed_pages: set[int] = set()

    log.info("KVKK listesi: toplam sayfa=%s | ilk sayfa=%s kayit", total_pages, len(first_page_items))
    terminal.info("listeleme basladi", toplam_sayfa=total_pages, ilk_sayfa_kayit=len(first_page_items), workers=args.workers, dry_run=args.dry_run)

    for page in range(2, total_pages + 1):
        if args.limit and len(discovered) >= args.limit:
            break
        time.sleep(PAGE_DELAY)
        try:
            _, items = fetch_page(page)
        except Exception as exc:
            log.warning("Sayfa okunamadi: %s | %s", page, exc)
            write_error_event({"source": "kvkk", "code": "page_fetch_failed", "page": page, "message": str(exc)})
            failed_pages.add(page)
            continue
        page_items = dedupe_items([{**item, "_page": page} for item in items])
        page_to_items[page] = page_items
        for item in page_items:
            if item["content_id"] in discovered_ids:
                continue
            discovered.append(item)
            discovered_ids.add(item["content_id"])
        terminal.progress("listeleme", current=page, total=total_pages, discovered=len(discovered))

    if args.limit:
        discovered = discovered[: args.limit]

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Kayit islenemedi: %s | %s", item["content_id"], exc)
                write_error_event({"source": "kvkk", "code": "item_process_failed", "content_id": item["content_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": "", "bytes_written": 0})
            last_result = results[-1]
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=last_result["status"])
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item
                for item in discovered
            }
            completed_count = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("Kayit islenemedi: %s | %s", item["content_id"], exc)
                    write_error_event({"source": "kvkk", "code": "item_process_failed", "content_id": item["content_id"], "message": str(exc)})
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

    resolved_items: dict[str, dict[str, Any]] = {item["content_id"]: item for item in discovered}
    for result in results:
        resolved_item = result.get("resolved_item")
        if resolved_item:
            resolved_items[resolved_item["content_id"]] = resolved_item

    manifest_entries = [
        {
            "doc_id": item["content_id"],
            "item_id": item["content_id"],
            "title": item.get("title", "")[:200],
            "karar_no": item.get("karar_no", ""),
            "karar_tarihi": item.get("karar_tarihi", ""),
            "karar_tarihi_iso": item.get("karar_tarihi_iso", ""),
            "konu_ozeti": item.get("konu_ozeti", ""),
            "source_url": item.get("source_url", ""),
            "detail_url": item.get("detail_url", ""),
            "pdf_url": item.get("pdf_url", ""),
            "path": f"metadata/meta_{item['content_id']}.json",
        }
        for item in resolved_items.values()
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(
                entry["doc_id"],
                source="kvkk",
                unit_key="kvkk",
                unit_label="KVKK Kurul Karar Ozetleri",
                title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"],
                source="kvkk",
                unit_key="kvkk",
                unit_label="KVKK Kurul Karar Ozetleri",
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
            source="kvkk",
            manifest_scope="global",
            unit_type="decision",
            manifests=[
                {
                    "unit_key": "kvkk",
                    "unit_label": "KVKK Kurul Karar Ozetleri",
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
            "source": "kvkk",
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
        "KVKK tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s removed=%s restored=%s",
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
