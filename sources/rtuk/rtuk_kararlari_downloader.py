#!/usr/bin/env python3
"""RTUK ilke kararlari ve kurul kararlari arsivi indirici."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html import escape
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
    detect_download_extension,
    ensure_jsonl_artifact,
    get_thread_session,
    metadata_json_path,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://www.rtuk.gov.tr"
SEED_PAGES: list[dict[str, str]] = [
    {
        "key": "ilke_kararlari",
        "label": "Ust Kurul Ilke Kararlari",
        "url": BASE_URL + "/ust-kurul-ilke-kararlari-36",
    },
    {
        "key": "arsiv_pdf",
        "label": "Ust Kurul Kararlari Arsivi",
        "url": BASE_URL + "/ust-kurul-kararlari-arsivi/4630",
    },
]

OUT_DIR = Path("data/raw/rtuk_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_rtuk.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_rtuk.json")
COVERAGE_REPORT_FILE = Path("data/registry/rtuk_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/rtuk_manifest_state.json")
LOG_FILE = Path("logs/scrapers/rtuk_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("RTUK_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("RTUK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("RTUK_PAGE_DELAY", "0.2"))
DOC_DELAY = float(os.getenv("RTUK_DOC_DELAY", "0.15"))
DOWNLOAD_SUFFIXES = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip")

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("rtuk", throttle_seconds=0.4)


def _build_rtuk_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": BASE_URL,
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("rtuk_kararlari", builder=_build_rtuk_session)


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


def slugify(value: str) -> str:
    normalized = value.lower().strip()
    normalized = normalized.translate(
        str.maketrans(
            {
                "ı": "i",
                "ü": "u",
                "ğ": "g",
                "ş": "s",
                "ö": "o",
                "ç": "c",
                "İ": "I",
                "Ü": "U",
                "Ğ": "G",
                "Ş": "S",
                "Ö": "O",
                "Ç": "C",
            }
        )
    )
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:100] or "karar"


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def is_download_url(url: str) -> bool:
    return urlparse(url).path.lower().endswith(DOWNLOAD_SUFFIXES)


def make_doc_id(category_key: str, url: str, title: str) -> str:
    tail = Path(urlparse(url).path).stem or title
    return f"rtuk_{category_key}_{slugify(tail)}"


def parse_ilke_list_page(html: str, *, page_url: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for link in soup.select("h3 a[href]"):
        href = urljoin(page_url, link.get("href", "").strip())
        title = normalize_space(link.get_text(" ", strip=True))
        if not href or href in seen_urls or not title:
            continue
        seen_urls.add(href)
        doc_id = make_doc_id("ilke_kararlari", href, title)
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "category": "ilke_kararlari",
                "category_label": "Ust Kurul Ilke Kararlari",
                "title": title,
                "source_url": href,
                "detail_url": href,
                "download_url": "",
                "record_type": "detail",
                "year": "",
            }
        )
    return items


def parse_archive_list_page(html: str, *, page_url: str) -> list[dict[str, Any]]:
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for link in soup.select("a[href]"):
        href = urljoin(page_url, link.get("href", "").strip())
        if not href or href in seen_urls or not is_download_url(href):
            continue
        seen_urls.add(href)
        text = normalize_space(link.get_text(" ", strip=True))
        year_match = re.search(r"(20\d{2})", href)
        year = year_match.group(1) if year_match else ""
        title = text or f"RTUK Kurul Kararlari Arsivi {year or Path(urlparse(href).path).stem}"
        doc_id = make_doc_id("arsiv_pdf", href, title)
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "category": "arsiv_pdf",
                "category_label": "Ust Kurul Kararlari Arsivi",
                "title": title,
                "source_url": page_url,
                "detail_url": "",
                "download_url": href,
                "record_type": "archive_pdf",
                "year": year,
            }
        )
    return items


def parse_ilke_detail_page(html: str, *, detail_url: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    article = soup.select_one("article")
    title_node = soup.select_one("article h5, h5, article h3, h3")
    title = normalize_space(title_node.get_text(" ", strip=True) if title_node else "")
    content_html = str(article) if article is not None else ""
    content_text = normalize_space(article.get_text(" ", strip=True) if article is not None else "")
    links: list[str] = []
    seen: set[str] = set()
    for link in soup.select("article a[href], a[href]"):
        href = urljoin(detail_url, link.get("href", "").strip())
        if not href or href in seen:
            continue
        seen.add(href)
        links.append(href)
    download_links = [link for link in links if is_download_url(link)]
    return {
        "title": title,
        "content_html": content_html,
        "content_text": content_text,
        "download_url": download_links[0] if len(download_links) == 1 else "",
        "links": links,
        "source_url": detail_url,
    }


def resolve_item(item: dict[str, Any]) -> dict[str, Any]:
    if item.get("download_url") or not item.get("detail_url"):
        return item
    time.sleep(PAGE_DELAY)
    detail = parse_ilke_detail_page(fetch_html(item["detail_url"]), detail_url=item["detail_url"])
    resolved = dict(item)
    resolved["title"] = detail.get("title") or item["title"]
    resolved["content_html"] = detail.get("content_html", "")
    resolved["content_text"] = detail.get("content_text", "")
    resolved["links"] = detail.get("links", [])
    resolved["source_url"] = detail.get("source_url") or item["detail_url"]
    resolved["download_url"] = detail.get("download_url", "")
    return resolved


def collect_all_items(*, category_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_categories: set[str] = set()
    for page in SEED_PAGES:
        if category_filter and page["key"] != category_filter:
            continue
        time.sleep(PAGE_DELAY)
        try:
            html = fetch_html(page["url"])
            seed_items = (
                parse_ilke_list_page(html, page_url=page["url"])
                if page["key"] == "ilke_kararlari"
                else parse_archive_list_page(html, page_url=page["url"])
            )
        except Exception as exc:
            log.error("RTUK seed page okunamadi: %s | %s", page["key"], exc)
            failed_categories.add(page["key"])
            continue
        for seed_item in seed_items:
            try:
                resolved = resolve_item(seed_item)
            except Exception as exc:
                log.warning("RTUK detail cozulemedi: %s | %s", seed_item.get("detail_url"), exc)
                resolved = dict(seed_item)
            if resolved["doc_id"] in discovered_ids:
                continue
            discovered.append(resolved)
            discovered_ids.add(resolved["doc_id"])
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


def build_html_artifact(item: dict[str, Any]) -> bytes:
    links_html = "".join(
        f'<li><a href="{escape(link)}">{escape(link)}</a></li>'
        for link in item.get("links", [])
    )
    html = f"""<!doctype html>
<html lang="tr">
<head>
  <meta charset="utf-8" />
  <title>{escape(item.get("title", ""))}</title>
</head>
<body>
  <h1>{escape(item.get("title", ""))}</h1>
  <ul>
    <li>Kategori: {escape(item.get("category_label", ""))}</li>
    <li>Kaynak: <a href="{escape(item.get("source_url", ""))}">{escape(item.get("source_url", ""))}</a></li>
  </ul>
  <div>{item.get("content_html", "")}</div>
  <h2>Baglantilar</h2>
  <ul>{links_html}</ul>
</body>
</html>
"""
    return html.encode("utf-8")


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
        "rtuk",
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
            "artifact_kind": "download",
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": extension,
        "artifact_kind": "download",
    }


def write_html_resource(item: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    final_path = OUT_DIR / f"{artifact_stem}.html"
    temp_path = final_path.with_suffix(".html.download")
    atomic_write_bytes(temp_path, build_html_artifact(item))
    result = hash_registry.check_and_register(temp_path, item["doc_id"], "rtuk", path_hint=str(final_path))
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": ".html",
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
            "artifact_kind": "html",
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ".html",
        "artifact_kind": "html",
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{item.get('year') or 'na'}__{slugify(item.get('title', ''))}__{doc_id}"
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
        guessed_extension = ".pdf" if item.get("download_url") else ".html"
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

    artifact_result = (
        download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
        if item.get("download_url")
        else write_html_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    )
    artifact_status = str(artifact_result["status"])
    payload = dict(item)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": artifact_result.get("saved_extension", ""),
            "artifact_kind": artifact_result.get("artifact_kind", ""),
        }
    )
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = artifact_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = artifact_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(
    *,
    category_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_categories: set[str],
) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page in SEED_PAGES:
        key = page["key"]
        items = category_to_items.get(key, [])
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"rtuk:{key}",
                source_label=f"RTUK {page['label']}",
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
    category_keys = [page["key"] for page in SEED_PAGES]
    parser = argparse.ArgumentParser(description="RTUK karar ve ilke karari indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--category", default="", choices=[""] + category_keys, help=f"Sadece belirtilen RTUK kategorisini isle: {category_keys}")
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
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="categories")
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="rtuk", unit_key="rtuk", unit_label="RTUK Kararlari")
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
        log.error("RTUK listeleme basarisiz: %s", exc)
        write_error_event({"source": "rtuk", "code": "listing_failed", "message": str(exc)})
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
                log.error("RTUK kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "rtuk", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item for item in discovered}
            completed_count = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("RTUK kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "rtuk", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed_count += 1
                terminal.progress("belgeler", current=completed_count, total=len(discovered), force=completed_count == len(discovered))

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
            "record_type": item.get("record_type", ""),
            "source_url": item["source_url"],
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
            removed_registry.record_removed(entry["doc_id"], source="rtuk", unit_key="rtuk", unit_label="RTUK Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="rtuk", unit_key="rtuk", unit_label="RTUK Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="rtuk",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{"unit_key": "rtuk", "unit_label": "RTUK Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "rtuk",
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

    log.info("RTUK tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s", len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count)
    terminal.summary("calistirma tamamlandi", belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
