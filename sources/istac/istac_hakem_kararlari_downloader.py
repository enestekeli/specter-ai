#!/usr/bin/env python3
"""ISTAC hakem kararlari indirici."""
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
    HashRegistry,
    Manifest,
    RemovedRegistry,
    TerminalReporter,
    atomic_append_jsonl,
    atomic_write_bytes,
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


BASE_URL = "https://tahkim.istac.org.tr"
LIST_URL = BASE_URL + "/core/hakem-kararlari/tr/"

OUT_DIR = Path("data/raw/istac_hakem_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_istac.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_istac.json")
COVERAGE_REPORT_FILE = Path("data/registry/istac_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/istac_manifest_state.json")
LOG_FILE = Path("logs/scrapers/istac_hakem_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"

MAX_WORKERS = int(os.getenv("ISTAC_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("ISTAC_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("ISTAC_PAGE_DELAY", "0.08"))
DOC_DELAY = float(os.getenv("ISTAC_DOC_DELAY", "0.05"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("istac", throttle_seconds=0.4)


def _build_session() -> requests.Session:
    session = build_session(pool_connections=6, pool_maxsize=12)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": LIST_URL,
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("istac_hakem_kararlari", builder=_build_session)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def slugify(value: str) -> str:
    normalized = normalize_space(value).lower()
    normalized = normalized.translate(str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU"))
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
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding or "utf-8"
    return response.text


def parse_list_page(html: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    cards = soup.select("div.bg-white.border.border-gray-200.rounded-lg.overflow-hidden")
    if not cards:
        cards = soup.select("div.bg-white.shadow-sm.rounded-lg.overflow-hidden > div.divide-y > div")
    for card in cards:
        anchor = card.select_one('a[href*="/core/hakem-kararlari/tr/"]')
        if anchor is None:
            continue
        detail_url = urljoin(BASE_URL, anchor.get("href", "").strip())
        if detail_url in seen_urls or detail_url.rstrip("/") == LIST_URL.rstrip("/"):
            continue
        seen_urls.add(detail_url)
        title = normalize_space((card.select_one("h3") or card.select_one(".text-lg") or anchor).get_text(" ", strip=True)) or "Hakem Karari"
        date_text = ""
        for candidate in card.select("p, div, span"):
            text = normalize_space(candidate.get_text(" ", strip=True))
            if re.search(r"\b(Oca|Şub|Sub|Mar|Nis|May|Haz|Tem|Ağu|Agu|Eyl|Eki|Kas|Ara)\b", text):
                date_text = text
                break
        slug = detail_url.rstrip("/").rsplit("/", 1)[-1]
        items.append(
            {
                "item_id": f"istac_{slug}",
                "doc_id": f"istac_{slug}",
                "slug": slug,
                "category": "hakem_karari",
                "category_label": "ISTAC Hakem Karari",
                "title": title,
                "decision_date_text": date_text,
                "source_url": LIST_URL,
                "download_url": detail_url,
                "record_type": "html",
            }
        )
    return items


def parse_detail_page(html: str, *, detail_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    title = normalize_space((soup.select_one("h1") or soup.select_one("title")).get_text(" ", strip=True))
    date_text = ""
    for candidate in soup.select("div, p, span"):
        text = normalize_space(candidate.get_text(" ", strip=True))
        if re.search(r"\b(Oca|Şub|Sub|Mar|Nis|May|Haz|Tem|Ağu|Agu|Eyl|Eki|Kas|Ara)\b", text):
            date_text = text
            break
    page_image_urls: list[str] = []
    for img in soup.select("img.pdf-page-image"):
        src = normalize_space(img.get("src", ""))
        if not src:
            continue
        page_image_urls.append(urljoin(BASE_URL, src))
    return {
        "title": title,
        "decision_date_text": date_text,
        "page_count": len(page_image_urls),
        "page_image_urls": page_image_urls,
        "detail_url": detail_url,
    }


def collect_all_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    try:
        items = parse_list_page(fetch_html(LIST_URL))
    except Exception as exc:
        log.error("ISTAC list fetch failed: %s", exc)
        return [], {"hakem_kararlari"}
    return (items[:limit] if limit else items), set()


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def download_detail_html(item: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    session = get_session()
    time.sleep(DOC_DELAY)
    response = request_with_retry(
        session,
        "GET",
        item["download_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    response.encoding = response.apparent_encoding or response.encoding or "utf-8"
    content = response.text.encode("utf-8")
    final_path = OUT_DIR / f"{artifact_stem}.html"
    temp_path = final_path.with_suffix(".html.download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "istac",
        path_hint=str(final_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {"status": "duplicate", "bytes_written": 0, "saved_path": str(final_path), "saved_extension": ".html", "detail_html": response.text}
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ".html",
        "detail_html": response.text,
    }


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{slugify(item['slug'])}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)

    if checkpoint.is_done(doc_id) and meta_path.exists():
        return {"status": "skip", "had_artifact": False, "item": item, "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(OUT_DIR / f"{artifact_stem}.html"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_result = download_detail_html(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    detail_meta = parse_detail_page(artifact_result["detail_html"], detail_url=item["download_url"])
    payload = dict(item)
    payload.update(detail_meta)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_result["status"],
            "saved_extension": artifact_result.get("saved_extension", ".html"),
        }
    )
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_result["status"] == "downloaded")
    return {"status": artifact_result["status"], "had_artifact": artifact_result["status"] == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(*, items: list[dict[str, Any]], results: list[dict[str, Any]], failed_units: set[str]) -> list[CoverageEntry]:
    category = "hakem_karari"
    return [
        CoverageEntry(
            source_key=f"istac:{category}",
            source_label="ISTAC hakem kararlari",
            expected_count=len(items),
            parsed_count=len(items),
            ok=sum(1 for result in results if result["status"] == "downloaded"),
            skip=sum(1 for result in results if result["status"] in {"skip", "dry_run"}),
            duplicate=sum(1 for result in results if result["status"] == "duplicate"),
            fail=sum(1 for result in results if result["status"] == "error"),
            has_failures=bool(failed_units) or any(result["status"] == "error" for result in results),
            extra={"category": category, "document_count": len(items)},
        )
    ]


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="ISTAC hakem kararlari indirici")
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
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="istac", unit_key="istac", unit_label="ISTAC Hakem Kararlari")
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
        write_error_event({"source": "istac", "code": "listing_failed", "message": str(exc)})
        raise

    terminal.info("listeleme tamamlandi", bulunan=len(discovered), kategori=1 if discovered else 0, basarisiz=len(failed_units))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("ISTAC kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "istac", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("ISTAC kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "istac", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(items=discovered, results=results, failed_units=failed_units):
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
            removed_registry.record_removed(entry["doc_id"], source="istac", unit_key="istac", unit_label="ISTAC Hakem Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="istac", unit_key="istac", unit_label="ISTAC Hakem Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="istac",
            manifest_scope="global",
            unit_type="document",
            manifests=[{"unit_key": "istac", "unit_label": "ISTAC Hakem Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "istac",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_units) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run},
            "scope": {
                "unit_type": "category",
                "units_total": 1 + len(failed_units),
                "units_processed": 1 if discovered else 0,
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
