#!/usr/bin/env python3
"""Danistay kamuya acik karar corpus indirici."""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html import unescape as html_unescape
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote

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


BASE_URL = "https://karararama.danistay.gov.tr"
SEARCH_URL = BASE_URL + "/?dokumanTuruAdi=DANISTAYKARAR"
DETAIL_SEARCH_URL = BASE_URL + "/detayliArama"
DETAIL_LIST_URL = BASE_URL + "/aramadetaylist"
DOCUMENT_URL = BASE_URL + "/getDokuman"

OUT_DIR = Path("data/raw/danistay_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_danistay.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_danistay.json")
COVERAGE_REPORT_FILE = Path("data/registry/danistay_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/danistay_manifest_state.json")
LOG_FILE = Path("logs/scrapers/danistay_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"

MAX_WORKERS = int(os.getenv("DANISTAY_MAX_WORKERS", "2"))
REQUEST_TIMEOUT = int(os.getenv("DANISTAY_TIMEOUT", "60"))
LIST_DELAY = float(os.getenv("DANISTAY_LIST_DELAY", "0.5"))
DOC_DELAY = float(os.getenv("DANISTAY_DOC_DELAY", "2.0"))
PAGE_SIZE = int(os.getenv("DANISTAY_PAGE_SIZE", "100"))
MAX_PAGE_SIZE = 100
LIST_MIN_INTERVAL = float(os.getenv("DANISTAY_LIST_MIN_INTERVAL", "1.0"))
LIST_RETRY_BASE = float(os.getenv("DANISTAY_LIST_RETRY_BASE", "3.0"))
LIST_RETRY_MAX = float(os.getenv("DANISTAY_LIST_RETRY_MAX", "60"))
LIST_MAX_RETRIES = int(os.getenv("DANISTAY_LIST_MAX_RETRIES", "8"))
LIST_JITTER_MAX = float(os.getenv("DANISTAY_LIST_JITTER_MAX", "0"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("danistay", throttle_seconds=0.4)


class AdaptiveThrottle:
    def __init__(self, *, min_interval: float, jitter_max: float = 0.0) -> None:
        self.min_interval = max(0.0, min_interval)
        self.jitter_max = max(0.0, jitter_max)
        self._lock = Lock()
        self._next_allowed_at = 0.0
        self._cooldown_until = 0.0

    def wait_turn(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                target = max(self._next_allowed_at, self._cooldown_until)
                wait_for = target - now
                if wait_for <= 0:
                    jitter = random.uniform(0.0, self.jitter_max) if self.jitter_max else 0.0
                    self._next_allowed_at = now + self.min_interval + jitter
                    return
            time.sleep(min(wait_for, 0.5))

    def penalize(self, seconds: float) -> None:
        if seconds <= 0:
            return
        with self._lock:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + seconds)


LIST_THROTTLE = AdaptiveThrottle(min_interval=LIST_MIN_INTERVAL, jitter_max=LIST_JITTER_MAX)


def _build_session() -> requests.Session:
    session = build_session(base_url=BASE_URL, pool_connections=8, pool_maxsize=16)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Origin": BASE_URL,
            "Referer": SEARCH_URL,
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("danistay_kararlari", builder=_build_session)


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def slugify(value: str) -> str:
    normalized = normalize_space(value).lower()
    normalized = normalized.translate(
        str.maketrans(
            {
                "ç": "c",
                "ğ": "g",
                "ı": "i",
                "ö": "o",
                "ş": "s",
                "ü": "u",
                "â": "a",
                "î": "i",
                "û": "u",
                "Ç": "C",
                "Ğ": "G",
                "İ": "I",
                "Ö": "O",
                "Ş": "S",
                "Ü": "U",
                "Â": "A",
                "Î": "I",
                "Û": "U",
            }
        )
    )
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:120] or "karar"


def to_iso_date(value: str) -> str:
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", normalize_space(value))
    if not match:
        return ""
    day, month, year = match.groups()
    return f"{year}-{month}-{day}"


def _extract_field(text: str, pattern: str) -> str:
    match = re.search(pattern, text, re.I)
    return normalize_space(match.group(1)) if match else ""


def fetch_search_page_html() -> str:
    session = get_session()
    response = send_list_request(session, "GET", SEARCH_URL)
    response.raise_for_status()
    return response.text


def parse_search_page(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    chambers = [
        normalize_space(option.get("value", ""))
        for option in soup.select("#daire option")
        if normalize_space(option.get("value", ""))
    ]
    stat_text = normalize_space((soup.select_one("#istatistik") or soup).get_text(" ", strip=True))
    match = re.search(r"\(\s*([\d.]+)\s*ADET DOK[ÜU]MAN", stat_text, re.I)
    reported_total = int(match.group(1).replace(".", "")) if match else None
    captcha_text = normalize_space((soup.select_one("#isDisplayCaptcha") or soup.new_tag("span")).get_text(" ", strip=True)).lower()
    return {"chambers": chambers, "reported_total": reported_total, "captcha_enabled": captcha_text == "true"}


def post_detail_search(chamber: str) -> str:
    session = get_session()
    response = send_list_request(session, "POST", DETAIL_SEARCH_URL, json={"data": {"daire": chamber}})
    response.raise_for_status()
    return response.text


def fetch_results_page(*, chamber: str, page_number: int, page_size: int = PAGE_SIZE) -> dict[str, Any]:
    session = get_session()
    response = send_list_request(
        session,
        "POST",
        DETAIL_LIST_URL,
        json={"data": {"daire": chamber, "pageSize": str(min(page_size, MAX_PAGE_SIZE)), "pageNumber": str(page_number)}},
    )
    response.raise_for_status()
    data = response.json()
    metadata = data.get("metadata") or {}
    if metadata.get("FMTY") == "ERROR":
        raise RuntimeError(f"Danistay list endpoint error for {chamber}: {metadata.get('FMTE') or metadata.get('FMU') or 'unknown'}")
    return data


def parse_retry_after_seconds(response: requests.Response, attempt: int) -> float:
    header = normalize_space(response.headers.get("Retry-After", ""))
    if header.isdigit():
        return min(float(header), LIST_RETRY_MAX)
    return min(LIST_RETRY_BASE * (2 ** max(attempt - 1, 0)), LIST_RETRY_MAX)


def send_list_request(session: requests.Session, method: str, url: str, **kwargs: Any) -> requests.Response:
    last_response: requests.Response | None = None
    for attempt in range(1, LIST_MAX_RETRIES + 1):
        LIST_THROTTLE.wait_turn()
        response = session.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
        last_response = response
        if response.status_code == 429:
            cooldown = parse_retry_after_seconds(response, attempt)
            LIST_THROTTLE.penalize(cooldown)
            log.warning("Danistay rate limited | method=%s | url=%s | attempt=%s | cooldown=%.2f", method, url, attempt, cooldown)
            continue
        if response.status_code in {500, 502, 503, 504}:
            cooldown = min(LIST_RETRY_BASE * (2 ** max(attempt - 1, 0)), LIST_RETRY_MAX)
            log.warning("Danistay transient list error | status=%s | method=%s | url=%s | attempt=%s | cooldown=%.2f", response.status_code, method, url, attempt, cooldown)
            time.sleep(cooldown)
            continue
        return response
    assert last_response is not None
    last_response.raise_for_status()
    return last_response


def parse_results_payload(payload: dict[str, Any], *, chamber: str) -> tuple[list[dict[str, Any]], int]:
    container = payload.get("data") or {}
    total = int(container.get("recordsTotal") or 0)
    items: list[dict[str, Any]] = []
    for row in container.get("data") or []:
        decision_id = normalize_space(str(row.get("id") or ""))
        if not decision_id:
            continue
        esas_no = normalize_space(str(row.get("esasNo") or ""))
        karar_no = normalize_space(str(row.get("kararNo") or ""))
        karar_tarihi = normalize_space(str(row.get("kararTarihi") or ""))
        chamber_label = normalize_space(str(row.get("daireKurul") or chamber))
        aranan_kelime = normalize_space(str(row.get("arananKelime") or chamber_label or chamber))
        doc_id = f"danistay_{decision_id}"
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "decision_id": decision_id,
                "category": slugify(chamber_label),
                "category_label": chamber_label,
                "record_type": "json",
                "title": f"{chamber_label} {esas_no} E. {karar_no} K.".strip(),
                "daire_kurul": chamber_label,
                "esas_no": esas_no,
                "karar_no": karar_no,
                "karar_tarihi": karar_tarihi,
                "karar_tarihi_iso": to_iso_date(karar_tarihi),
                "aranan_kelime": aranan_kelime,
                "source_url": SEARCH_URL,
                "detail_url": f"{DOCUMENT_URL}?id={quote(decision_id)}&arananKelime={quote(aranan_kelime)}",
            }
        )
    return items, total


def fetch_document_html(item: dict[str, Any]) -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        item["detail_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=5,
        backoff_base=3.0,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    return response.text


def parse_document_page(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    hidden = soup.select_one("#hiddencontent")
    hidden_markup = hidden.get_text("", strip=False) if hidden else ""
    decoded_markup = html_unescape(hidden_markup)
    decoded_soup = BeautifulSoup(decoded_markup, "html.parser")
    lines = [normalize_space(line) for line in decoded_soup.get_text("\n", strip=False).splitlines() if normalize_space(line)]
    full_text = "\n".join(lines)
    return {
        "title_line": lines[0] if lines else "",
        "document_text": full_text,
        "text_length": len(full_text),
        "line_count": len(lines),
        "parsed_esas_no": _extract_field(full_text, r"Esas No\s*:\s*([^\n]+)"),
        "parsed_karar_no": _extract_field(full_text, r"Karar No\s*:\s*([^\n]+)"),
    }


def collect_all_items(*, chamber_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], dict[str, int], set[str], int | None]:
    search_page = parse_search_page(fetch_search_page_html())
    chambers = [chamber_filter] if chamber_filter else search_page["chambers"]
    discovered: list[dict[str, Any]] = []
    chamber_counts: dict[str, int] = {}
    failed_chambers: set[str] = set()

    for chamber in chambers:
        time.sleep(LIST_DELAY)
        try:
            post_detail_search(chamber)
            first_items, total = parse_results_payload(fetch_results_page(chamber=chamber, page_number=1), chamber=chamber)
        except Exception as exc:
            log.error("Danistay chamber listing failed: %s | %s", chamber, exc)
            failed_chambers.add(chamber)
            continue

        chamber_counts[chamber] = total
        if total == 0:
            continue

        discovered.extend(first_items)
        if limit and len(discovered) >= limit:
            return discovered[:limit], chamber_counts, failed_chambers, search_page["reported_total"]

        total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        terminal.info("chamber hazir", chamber=chamber, toplam=total, sayfa=total_pages)
        for page_number in range(2, total_pages + 1):
            time.sleep(LIST_DELAY)
            try:
                items, _ = parse_results_payload(fetch_results_page(chamber=chamber, page_number=page_number), chamber=chamber)
            except Exception as exc:
                log.error("Danistay page fetch failed: %s page=%s | %s", chamber, page_number, exc)
                failed_chambers.add(chamber)
                break
            discovered.extend(items)
            terminal.progress("listeleme", current=page_number, total=total_pages, force=page_number == total_pages, chamber=chamber)
            if limit and len(discovered) >= limit:
                return discovered[:limit], chamber_counts, failed_chambers, search_page["reported_total"]
    return discovered, chamber_counts, failed_chambers, search_page["reported_total"]


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def write_json_resource(item: dict[str, Any], detail_payload: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    final_path = OUT_DIR / f"{artifact_stem}.json"
    temp_path = final_path.with_suffix(".json.download")
    payload = {
        "source": "danistay",
        "decision_id": item["decision_id"],
        "daire_kurul": item["daire_kurul"],
        "esas_no": item["esas_no"],
        "karar_no": item["karar_no"],
        "karar_tarihi": item["karar_tarihi"],
        "karar_tarihi_iso": item.get("karar_tarihi_iso", ""),
        "aranan_kelime": item["aranan_kelime"],
        "detail_url": item["detail_url"],
        "title": item["title"],
        "title_line": detail_payload.get("title_line", ""),
        "document_text": detail_payload.get("document_text", ""),
        "text_length": detail_payload.get("text_length", 0),
        "line_count": detail_payload.get("line_count", 0),
        "parsed_esas_no": detail_payload.get("parsed_esas_no", ""),
        "parsed_karar_no": detail_payload.get("parsed_karar_no", ""),
        "fetched_at": datetime.now().isoformat(),
    }
    atomic_write_bytes(temp_path, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
    result = hash_registry.check_and_register(temp_path, item["doc_id"], "danistay", path_hint=str(final_path))
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {"status": "duplicate", "bytes_written": 0, "saved_path": str(final_path), "saved_extension": ".json"}
    temp_path.replace(final_path)
    return {"status": "downloaded", "bytes_written": final_path.stat().st_size, "saved_path": str(final_path), "saved_extension": ".json"}


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{item.get('karar_tarihi_iso') or 'na'}__{item['decision_id']}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    if checkpoint.is_done(doc_id) and meta_path.exists():
        return {"status": "skip", "had_artifact": False, "item": item, "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update({"saved_path": str(OUT_DIR / f"{artifact_stem}.json"), "saved_at": datetime.now().isoformat(), "dry_run": True})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    time.sleep(DOC_DELAY)
    detail_payload = parse_document_page(fetch_document_html(item))
    artifact_result = write_json_resource(item, detail_payload, artifact_stem=artifact_stem, hash_registry=hash_registry)
    metadata_payload = dict(item)
    metadata_payload.update(
        {
            "title_line": detail_payload.get("title_line", ""),
            "text_length": detail_payload.get("text_length", 0),
            "line_count": detail_payload.get("line_count", 0),
            "parsed_esas_no": detail_payload.get("parsed_esas_no", ""),
            "parsed_karar_no": detail_payload.get("parsed_karar_no", ""),
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_result["status"],
            "saved_extension": artifact_result.get("saved_extension", ".json"),
        }
    )
    atomic_write_json(meta_path, metadata_payload)
    checkpoint.mark(doc_id, had_artifact=artifact_result["status"] == "downloaded")
    return {"status": artifact_result["status"], "had_artifact": artifact_result["status"] == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(*, chamber_counts: dict[str, int], items: list[dict[str, Any]], results: list[dict[str, Any]], failed_chambers: set[str]) -> list[CoverageEntry]:
    result_by_doc = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    items_by_chamber: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        items_by_chamber.setdefault(item["daire_kurul"], []).append(item)
    entries: list[CoverageEntry] = []
    for chamber, expected in chamber_counts.items():
        chamber_items = items_by_chamber.get(chamber, [])
        chamber_results = [result_by_doc[item["doc_id"]] for item in chamber_items if item["doc_id"] in result_by_doc]
        entries.append(
            CoverageEntry(
                source_key=f"danistay:{slugify(chamber)}",
                source_label=f"Danistay {chamber}",
                expected_count=expected,
                parsed_count=len(chamber_items),
                ok=sum(1 for result in chamber_results if result["status"] == "downloaded"),
                skip=sum(1 for result in chamber_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in chamber_results if result["status"] == "duplicate"),
                fail=sum(1 for result in chamber_results if result["status"] == "error"),
                has_failures=chamber in failed_chambers or any(result["status"] == "error" for result in chamber_results),
                extra={"chamber": chamber, "document_count": len(chamber_items)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.chamber])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Danistay karar arama indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--chamber", default="", help="Sadece belirtilen daire/kurulu isle")
    return parser.parse_known_args()[0]


def main() -> None:
    args = parse_args()
    run_started_at = datetime.now()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "metadata").mkdir(parents=True, exist_ok=True)

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=100)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=100)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="chambers")
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="danistay", unit_key="danistay", unit_label="Danistay Kararlari")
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

    terminal.info("listeleme basladi", chamber=args.chamber or "tumu", workers=args.workers, dry_run=args.dry_run, limit=args.limit or None)
    discovered, chamber_counts, failed_chambers, reported_total = collect_all_items(chamber_filter=args.chamber, limit=args.limit)
    terminal.info("listeleme tamamlandi", bulunan=len(discovered), chamber=len(chamber_counts), basarisiz=len(failed_chambers), raporlanan_toplam=reported_total or 0)

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Danistay kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "danistay", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("Danistay kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "danistay", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(chamber_counts=chamber_counts, items=discovered, results=results, failed_chambers=failed_chambers):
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
            "daire_kurul": item["daire_kurul"],
            "esas_no": item.get("esas_no", ""),
            "karar_no": item.get("karar_no", ""),
            "karar_tarihi": item.get("karar_tarihi", ""),
            "detail_url": item["detail_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(entry["doc_id"], source="danistay", unit_key="danistay", unit_label="Danistay Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="danistay", unit_key="danistay", unit_label="Danistay Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="danistay",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{"unit_key": "danistay", "unit_label": "Danistay Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "danistay",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_chambers) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run, "chamber": args.chamber or None},
            "scope": {"unit_type": "chamber", "units_total": len(chamber_counts) + len(failed_chambers), "units_processed": len(chamber_counts), "units_failed": len(failed_chambers)},
            "documents": {
                "reported_total": reported_total,
                "expected_total": sum(chamber_counts.values()),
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

    terminal.summary("calistirma tamamlandi", chamber=len(chamber_counts), belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
