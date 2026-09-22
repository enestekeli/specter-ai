#!/usr/bin/env python3
"""TBB Bireysel Musteri Hakem Heyeti acik belge indirici."""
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
from urllib.parse import urljoin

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


BASE_URL = "https://www.tbb.org.tr"
SEED_SOURCES: list[dict[str, Any]] = [
    {
        "key": "yillik_rapor",
        "label": "TBB Hakem Heyeti Yillik Raporlari",
        "page_url": BASE_URL + "/faaliyetler/bireysel-musteri-hakem-heyeti/yillik-raporlar",
        "include_href_tokens": ("/yillik-raporlar/pdf/",),
        "include_text_tokens": ("hakem heyeti", "faaliyet raporu", "yillik faaliyet raporu"),
    },
    {
        "key": "duzenleme",
        "label": "TBB Hakem Heyeti Ilgili Duzenlemeler",
        "page_url": BASE_URL + "/finansal-tuketici/bireysel-musteri-hakem-heyeti/ilgili-duzenlemeler",
        "include_href_tokens": ("/pdf/faaliyetler/",),
        "include_text_tokens": ("teblig", "olusumu", "calisma esas"),
    },
    {
        "key": "basvuru_formu",
        "label": "TBB Hakem Heyeti Basvuru Formu",
        "page_url": BASE_URL + "/finansal-tuketici/bireysel-musteri-hakem-heyeti/basvuru-formu",
        "include_href_tokens": ("/pdf/faaliyetler/",),
        "include_text_tokens": ("basvuru formu",),
    },
    {
        "key": "bilgi_brosuru",
        "label": "TBB Hakem Heyeti Bilgi Brosuru",
        "page_url": BASE_URL + "/finansal-tuketici/bireysel-musteri-hakem-heyeti/bilgi-brosuru",
        "include_href_tokens": ("/pdf/faaliyetler/",),
        "include_text_tokens": ("brosur", "broşür"),
    },
]

OUT_DIR = Path("data/raw/kararlar/tbb_hakem_heyeti")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_tbb_hakem_heyeti.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_tbb_hakem_heyeti.json")
COVERAGE_REPORT_FILE = Path("data/registry/tbb_hakem_heyeti_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/tbb_hakem_heyeti_manifest_state.json")
LOG_FILE = Path("logs/scrapers/tbb_hakem_heyeti.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("TBB_HAKEM_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("TBB_HAKEM_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("TBB_HAKEM_PAGE_DELAY", "0.12"))
DOC_DELAY = float(os.getenv("TBB_HAKEM_DOC_DELAY", "0.08"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("tbb_hakem_heyeti", throttle_seconds=0.4)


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
    return get_thread_session("tbb_hakem_heyeti", builder=_build_session)


def normalize_turkish(value: str) -> str:
    return value.translate(str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU"))


def slugify(value: str) -> str:
    normalized = normalize_turkish(value.lower().strip())
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:120] or "dokuman"


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def simplify(value: str) -> str:
    return slugify(normalize_space(value)).replace("_", " ")


def extract_year(value: str) -> str:
    match = re.search(r"(20\d{2})", value or "")
    return match.group(1) if match else ""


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
    return response.text


def should_include_link(source: dict[str, Any], href: str, text: str) -> bool:
    href_low = href.lower()
    text_low = simplify(text)
    href_ok = any(token in href_low for token in source.get("include_href_tokens", ()))
    text_ok = any(token in text_low for token in source.get("include_text_tokens", ()))
    return href_ok and text_ok


def derive_title(anchor_text: str, container_text: str, url: str, page_title: str) -> str:
    title = normalize_space(anchor_text)
    if title:
        return title
    title = normalize_space(container_text)
    if title:
        return title
    stem = Path(url.split("?", 1)[0]).stem.replace("_", " ")
    return normalize_space(f"{page_title} {stem}")


def parse_page_items(html: str, source: dict[str, Any]) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.select_one("h1")
    page_title = normalize_space(heading.get_text(" ", strip=True) if heading else "") or source["label"]
    content = soup.select_one("main") or soup
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for anchor in content.select("a[href]"):
        href = urljoin(source["page_url"], anchor.get("href", "").strip())
        if href in seen_urls:
            continue
        container = anchor.find_parent(["p", "div", "li", "td"]) or anchor
        title = derive_title(anchor.get_text(" ", strip=True), container.get_text(" ", strip=True), href, page_title)
        if not should_include_link(source, href, title):
            continue
        seen_urls.add(href)
        year = extract_year(title) or extract_year(href)
        doc_id = f"tbb_hakem_heyeti_{source['key']}_{slugify(title or href)}"
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "record_type": "pdf",
                "category": source["key"],
                "category_label": source["label"],
                "title": title,
                "year": year,
                "download_url": href,
                "source_url": source["page_url"],
                "page_title": page_title,
                "filename": Path(href.split("?", 1)[0]).name or f"{source['key']}.pdf",
            }
        )
    return items


def collect_all_items(*, category_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_categories: set[str] = set()

    for source in SEED_SOURCES:
        if category_filter and source["key"] != category_filter:
            continue
        time.sleep(PAGE_DELAY)
        try:
            html = fetch_html(source["page_url"])
            items = parse_page_items(html, source)
        except Exception as exc:
            log.error("TBB Hakem Heyeti liste fetch failed: %s | %s", source["key"], exc)
            failed_categories.add(source["key"])
            continue

        for item in items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered_ids.add(item["doc_id"])
            discovered.append(item)
            if limit and len(discovered) >= limit:
                return discovered, failed_categories

    return discovered, failed_categories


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
    extension = detect_download_extension(content, response.headers.get("Content-Type", ""), item["download_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "tbb_hakem_heyeti",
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


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{item.get('year') or 'na'}__{slugify(item['title'])}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_status = str(meta_payload.get("artifact_status") or ("dry_run" if meta_payload.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing_artifact is not None or previous_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "bytes_written": 0}

    if existing_artifact is not None and not dry_run and not hash_registry.has_changed(existing_artifact, doc_id):
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(existing_artifact),
                "saved_at": datetime.now().isoformat(),
                "artifact_status": "existing",
                "saved_extension": existing_artifact.suffix.lower(),
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(OUT_DIR / f"{artifact_stem}.pdf"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_result = download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    artifact_status = str(artifact_result["status"])
    payload = dict(item)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": artifact_result.get("saved_extension", ""),
        }
    )
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = artifact_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = artifact_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(*, category_to_items: dict[str, list[dict[str, Any]]], results: list[dict[str, Any]], failed_categories: set[str]) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for source in SEED_SOURCES:
        key = source["key"]
        items = category_to_items.get(key, [])
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"tbb_hakem_heyeti:{key}",
                source_label=source["label"],
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=key in failed_categories or any(result["status"] == "error" for result in page_results),
                extra={"category": key, "document_count": len(items)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.category])


def parse_args() -> argparse.Namespace:
    category_keys = [source["key"] for source in SEED_SOURCES]
    parser = argparse.ArgumentParser(description="TBB Bireysel Musteri Hakem Heyeti acik belge indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--category", default="", choices=[""] + category_keys, help=f"Sadece belirtilen kategoriyi isle: {category_keys}")
    return parser.parse_known_args()[0]


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=50)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=50)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="categories")
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="tbb_hakem_heyeti", unit_key="tbb_hakem_heyeti", unit_label="TBB Hakem Heyeti Belgeleri")
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    terminal.info("listeleme basladi", kategori=args.category or "tumu", workers=args.workers, dry_run=args.dry_run, limit=args.limit or None)
    try:
        discovered, failed_categories = collect_all_items(category_filter=args.category, limit=args.limit)
    except Exception as exc:
        log.error("TBB Hakem Heyeti listeleme basarisiz: %s", exc)
        write_error_event({"source": "tbb_hakem_heyeti", "code": "listing_failed", "message": str(exc)})
        return

    category_to_items: dict[str, list[dict[str, Any]]] = {}
    for item in discovered:
        category_to_items.setdefault(item["category"], []).append(item)
    terminal.info("listeleme tamamlandi", bulunan=len(discovered), basarisiz=len(failed_categories))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("TBB Hakem Heyeti kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "tbb_hakem_heyeti", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("TBB Hakem Heyeti kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "tbb_hakem_heyeti", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(category_to_items=category_to_items, results=results, failed_categories=failed_categories):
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
            "year": item.get("year", ""),
            "filename": item["filename"],
            "download_url": item["download_url"],
            "source_url": item["source_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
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
                source="tbb_hakem_heyeti",
                unit_key="tbb_hakem_heyeti",
                unit_label="TBB Hakem Heyeti Belgeleri",
                title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"],
                source="tbb_hakem_heyeti",
                unit_key="tbb_hakem_heyeti",
                unit_label="TBB Hakem Heyeti Belgeleri",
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
            source="tbb_hakem_heyeti",
            manifest_scope="global",
            unit_type="document",
            manifests=[
                {
                    "unit_key": "tbb_hakem_heyeti",
                    "unit_label": "TBB Hakem Heyeti Belgeleri",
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
            "source": "tbb_hakem_heyeti",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_categories) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run, "category": args.category or None},
            "scope": {"unit_type": "category", "units_total": len(category_to_items) + len(failed_categories), "units_processed": len(category_to_items), "units_failed": len(failed_categories)},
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
        "TBB Hakem Heyeti tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s",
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
