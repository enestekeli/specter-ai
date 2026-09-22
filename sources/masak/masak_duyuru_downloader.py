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
from html import unescape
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
    TerminalReporter,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://masak.hmb.gov.tr"
API_URL = BASE_URL + "/portal/v2/posts"
PAGES_API_URL = BASE_URL + "/portal/v2/pages"

OUT_DIR = Path("data/raw/kararlar/masak_duyuru")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_masak.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_masak.json")
COVERAGE_REPORT_FILE = Path("data/registry/masak_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/masak_manifest_state.json")
LOG_FILE = Path("logs/scrapers/masak_duyurulari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("MASAK_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("MASAK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("MASAK_PAGE_DELAY", "0.15"))
DOC_DELAY = float(os.getenv("MASAK_DOC_DELAY", "0.1"))
PAGE_SIZE = 50
PAGES_PAGE_SIZE = 100

CATEGORY_MAP = {
    1: "genel",
    8: "sinav",
    9: "basin_duyurusu",
    27: "yukumluluklere_uyum",
}
DOWNLOAD_SUFFIXES = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".ppt", ".pptx")
PAGE_INCLUDE_SLUG_TOKENS = {
    "rehber",
    "mevzuat",
    "teblig",
    "yaptirim",
    "sib",
    "kanun",
    "yonetmelik",
    "form",
}

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("masak", throttle_seconds=0.4)


def _build_masak_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": BASE_URL + "/duyuru",
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("masak_duyurulari", builder=_build_masak_session)


def slugify(value: str) -> str:
    normalized = value.lower().strip()
    normalized = normalized.translate(str.maketrans("ıüğşöçİÜĞŞÖÇ", "iugsocIUGSOC"))
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:100] or "duyuru"


def strip_html_text(html: str) -> str:
    text = BeautifulSoup(html or "", "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def extract_links_from_content(html: str) -> list[str]:
    soup = BeautifulSoup(html or "", "html.parser")
    links: list[str] = []
    seen: set[str] = set()
    for link in soup.select("a[href]"):
        href = urljoin(BASE_URL, link.get("href", "").strip())
        if not href or href in seen:
            continue
        seen.add(href)
        links.append(href)
    return links


def extract_refresh_target(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    meta = soup.select_one('meta[http-equiv="refresh" i]')
    if meta is None:
        return ""
    content = meta.get("content", "")
    match = re.search(r"url\s*=\s*(.+)$", content, flags=re.I)
    if not match:
        return ""
    return urljoin(BASE_URL, match.group(1).strip())


def pick_single_download_link(links: list[str], presentation_file: str) -> str:
    candidates = []
    if presentation_file:
        candidates.append(urljoin(BASE_URL, presentation_file))
    candidates.extend(link for link in links if link.lower().split("?")[0].endswith(DOWNLOAD_SUFFIXES))
    unique = []
    seen = set()
    for candidate in candidates:
        if candidate and candidate not in seen:
            seen.add(candidate)
            unique.append(candidate)
    return unique[0] if len(unique) == 1 else ""


def build_item_id(post_id: int) -> str:
    return f"masak_post_{post_id}"


def build_page_item_id(page_id: int) -> str:
    return f"masak_page_{page_id}"


def parse_post_record(raw: dict[str, Any]) -> dict[str, Any]:
    post_id = int(raw.get("id") or 0)
    title_html = str((raw.get("title") or {}).get("rendered") or "")
    excerpt_html = str((raw.get("excerpt") or {}).get("rendered") or "")
    content_html = str((raw.get("content") or {}).get("rendered") or "")
    slug = str(raw.get("slug") or "")
    category_ids = [int(value) for value in (raw.get("categories") or []) if str(value).isdigit()]
    links = extract_links_from_content(content_html)
    refresh_target = extract_refresh_target(content_html)
    presentation_file = str(raw.get("presentation_file") or "")
    download_url = pick_single_download_link(links, presentation_file)

    return {
        "item_id": build_item_id(post_id),
        "doc_id": build_item_id(post_id),
        "post_id": post_id,
        "slug": slug,
        "title": strip_html_text(title_html),
        "excerpt_text": strip_html_text(excerpt_html),
        "content_html": content_html,
        "content_text": strip_html_text(content_html),
        "date": str(raw.get("date") or "")[:10],
        "modified": str(raw.get("modified") or "")[:10],
        "link_count": len(links),
        "links": links,
        "refresh_target": refresh_target,
        "presentation_file": presentation_file,
        "download_url": download_url,
        "source_url": BASE_URL + f"/duyuru/{slug}" if slug else BASE_URL + "/duyuru",
        "category_ids": category_ids,
        "category_labels": [CATEGORY_MAP.get(value, f"cat_{value}") for value in category_ids],
        "record_type": "post",
    }


def should_include_page(raw: dict[str, Any]) -> bool:
    slug = str(raw.get("slug") or "")
    title = str((raw.get("title") or {}).get("rendered") or "")
    content = str((raw.get("content") or {}).get("rendered") or "")
    sidebar = str(raw.get("page_sidebar") or "")
    haystack = slugify(f"{slug} {title} {content} {sidebar}")
    return any(token in haystack for token in PAGE_INCLUDE_SLUG_TOKENS)


def parse_page_record(raw: dict[str, Any]) -> dict[str, Any]:
    page_id = int(raw.get("id") or 0)
    title_html = str((raw.get("title") or {}).get("rendered") or "")
    excerpt_html = str((raw.get("excerpt") or {}).get("rendered") or "")
    content_html = str((raw.get("content") or {}).get("rendered") or "")
    sidebar_html = str(raw.get("page_sidebar") or "")
    slug = str(raw.get("slug") or "")
    merged_html = content_html + "\n" + sidebar_html
    links = extract_links_from_content(merged_html)
    refresh_target = extract_refresh_target(merged_html)
    download_links = [link for link in links if link.lower().split("?")[0].endswith(DOWNLOAD_SUFFIXES)]

    return {
        "item_id": build_page_item_id(page_id),
        "doc_id": build_page_item_id(page_id),
        "page_id": page_id,
        "slug": slug,
        "title": strip_html_text(title_html),
        "excerpt_text": strip_html_text(excerpt_html),
        "content_html": merged_html,
        "content_text": strip_html_text(merged_html),
        "date": str(raw.get("date") or "")[:10],
        "modified": str(raw.get("modified") or "")[:10],
        "link_count": len(links),
        "links": links,
        "refresh_target": refresh_target,
        "presentation_file": "",
        "download_url": download_links[0] if len(download_links) == 1 else "",
        "source_url": BASE_URL + f"/{slug}" if slug else BASE_URL,
        "category_ids": [],
        "category_labels": ["reference_page"],
        "record_type": "page",
    }


def fetch_page(page: int) -> tuple[int, int, list[dict[str, Any]]]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        API_URL,
        params={"per_page": str(PAGE_SIZE), "page": str(page)},
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    total = int(response.headers.get("x-wp-total", "0") or 0)
    total_pages = int(response.headers.get("x-wp-totalpages", "1") or 1)
    items = [parse_post_record(raw) for raw in response.json()]
    return total, total_pages, items


def fetch_pages_page(page: int) -> tuple[int, int, list[dict[str, Any]]]:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        PAGES_API_URL,
        params={"per_page": str(PAGES_PAGE_SIZE), "page": str(page)},
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    total = int(response.headers.get("x-wp-total", "0") or 0)
    total_pages = int(response.headers.get("x-wp-totalpages", "1") or 1)
    items = [parse_page_record(raw) for raw in response.json() if should_include_page(raw)]
    return total, total_pages, items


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
        f'<li><a href="{link}">{link}</a></li>'
        for link in item.get("links", [])
    )
    html = f"""<!doctype html>
<html lang="tr">
<head>
  <meta charset="utf-8" />
  <title>{item.get("title", "")}</title>
</head>
<body>
  <h1>{item.get("title", "")}</h1>
  <ul>
    <li>Tarih: {item.get("date", "")}</li>
    <li>Slug: {item.get("slug", "")}</li>
    <li>Kategoriler: {", ".join(item.get("category_labels", []))}</li>
    <li>Kaynak: <a href="{item.get("source_url", "")}">{item.get("source_url", "")}</a></li>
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
    extension = detect_download_extension(response.content, response.headers.get("Content-Type", ""), item["download_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, response.content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "masak",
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
    result = hash_registry.check_and_register(temp_path, item["doc_id"], "masak", path_hint=str(final_path))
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
    raw_id = item.get("post_id") or item.get("page_id") or item["doc_id"]
    artifact_stem = f"masak_{raw_id}__{slugify(item.get('title', ''))}"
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
                "saved_path": str(OUT_DIR / f"{artifact_stem}.html"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    if item.get("download_url"):
        artifact_result = download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    else:
        artifact_result = write_html_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)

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
    return {
        "status": artifact_status,
        "had_artifact": artifact_status == "downloaded",
        "item": item,
        "bytes_written": int(artifact_result.get("bytes_written", 0)),
    }


def build_page_coverage(
    *,
    page_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_pages: set[int],
) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page in sorted(page_to_items):
        items = page_to_items[page]
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"masak:{page}",
                source_label=f"MASAK {page}",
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
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.category_id])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MASAK duyuru indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--category-id", type=int, default=0, help="Sadece belirtilen kategori id icin kayitlari isle")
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
        source="masak",
        unit_key="masak",
        unit_label="MASAK Duyurulari",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    page_to_items: dict[str, list[dict[str, Any]]] = {}
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_pages: set[int] = set()

    total_items = 0
    total_pages = 1
    current_page = 1
    current_ref_page = 1
    total_ref_pages = 1

    terminal.info("listeleme basladi", workers=args.workers, dry_run=args.dry_run, limit=args.limit or None, category_id=args.category_id or None)
    while current_page <= total_pages:
        time.sleep(PAGE_DELAY)
        try:
            total_items, total_pages, items = fetch_page(current_page)
        except Exception as exc:
            log.warning("MASAK sayfa okunamadi: %s | %s", current_page, exc)
            write_error_event({"source": "masak", "code": "page_fetch_failed", "page": current_page, "message": str(exc)})
            failed_pages.add(current_page)
            current_page += 1
            continue

        if args.category_id:
            items = [item for item in items if args.category_id in item["category_ids"]]
        page_to_items[f"posts:{current_page}"] = items
        for item in items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered.append(item)
            discovered_ids.add(item["doc_id"])
            if args.limit and len(discovered) >= args.limit:
                break
        terminal.progress("listeleme", current=current_page, total=total_pages, discovered=len(discovered))
        if args.limit and len(discovered) >= args.limit:
            break
        current_page += 1

    while not args.category_id and current_ref_page <= total_ref_pages and (not args.limit or len(discovered) < args.limit):
        time.sleep(PAGE_DELAY)
        try:
            _, total_ref_pages, items = fetch_pages_page(current_ref_page)
        except Exception as exc:
            log.warning("MASAK referans sayfa okunamadi: %s | %s", current_ref_page, exc)
            write_error_event({"source": "masak", "code": "reference_page_fetch_failed", "page": current_ref_page, "message": str(exc)})
            failed_pages.add(10_000 + current_ref_page)
            current_ref_page += 1
            continue

        page_to_items[f"pages:{current_ref_page}"] = items
        for item in items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered.append(item)
            discovered_ids.add(item["doc_id"])
            if args.limit and len(discovered) >= args.limit:
                break
        terminal.progress("referans_sayfalar", current=current_ref_page, total=total_ref_pages, discovered=len(discovered))
        current_ref_page += 1

    if args.limit:
        discovered = discovered[: args.limit]

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("MASAK kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "masak", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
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
                    log.error("MASAK kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "masak", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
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
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"][:220],
            "date": item["date"],
            "slug": item["slug"],
            "category_ids": item["category_ids"],
            "category_labels": item["category_labels"],
                    "source_url": item["source_url"],
                    "download_url": item["download_url"],
                    "refresh_target": item["refresh_target"],
                    "record_type": item.get("record_type", "post"),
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
                source="masak",
                unit_key="masak",
                unit_label="MASAK Duyurulari",
                title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"],
                source="masak",
                unit_key="masak",
                unit_label="MASAK Duyurulari",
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
            source="masak",
            manifest_scope="global",
            unit_type="post",
            manifests=[
                {
                    "unit_key": "masak",
                    "unit_label": "MASAK Duyurulari",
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
            "source": "masak",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_pages) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "category_id": args.category_id or None,
            },
            "scope": {
                "unit_type": "discovery_page",
                "units_total": max(total_pages + total_ref_pages, len(page_to_items) + len(failed_pages)),
                "units_processed": len(page_to_items),
                "units_failed": len(failed_pages),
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
        "MASAK tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s",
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
