#!/usr/bin/env python3
"""Uyusmazlik Mahkemesi karar indirici."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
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


BASE_URL = "https://kararlar.uyusmazlik.gov.tr"
LIST_URL = BASE_URL + "/Default"
OUT_DIR = Path("data/raw/kararlar/uyusmazlik_mahkemesi")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_uyusmazlik.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_uyusmazlik.json")
COVERAGE_REPORT_FILE = Path("data/registry/uyusmazlik_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/uyusmazlik_manifest_state.json")
LOG_FILE = Path("logs/scrapers/uyusmazlik_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("UYUSMAZLIK_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("UYUSMAZLIK_TIMEOUT", "90"))
PAGE_DELAY = float(os.getenv("UYUSMAZLIK_PAGE_DELAY", "0.15"))
DOC_DELAY = float(os.getenv("UYUSMAZLIK_DOC_DELAY", "0.1"))
PDFTOTEXT_CMD = shutil.which("pdftotext")

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("uyusmazlik", throttle_seconds=0.4)


def _build_uyusmazlik_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": LIST_URL,
            "Origin": BASE_URL,
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("uyusmazlik_kararlari", builder=_build_uyusmazlik_session)


def fetch_initial_page() -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        LIST_URL,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    return response.text


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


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
    return normalized.strip("_")[:120] or "karar"


def normalize_search_text(value: str) -> str:
    normalized = normalize_space(value).lower().replace("i̇", "i")
    return normalized.translate(
        str.maketrans(
            {
                "ı": "i",
                "ü": "u",
                "ğ": "g",
                "ş": "s",
                "ö": "o",
                "ç": "c",
            }
        )
    )


def build_doc_id(esas_no: str, karar_no: str) -> str:
    year_part = re.sub(r"[^\d]", "_", esas_no or "").strip("_")
    karar_part = re.sub(r"[^\d]", "_", karar_no or "").strip("_")
    return f"uyusmazlik_{year_part or 'unknown'}_{karar_part or 'unknown'}"


def to_iso_date(value: str) -> str:
    match = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", value.strip())
    if not match:
        return ""
    day, month, year = match.groups()
    return f"{year}-{month}-{day}"


def detect_pdf_text_tool() -> str | None:
    return PDFTOTEXT_CMD


def extract_text_from_pdf(pdf_path: Path, *, page_limit: int = 2) -> str:
    pdftotext_cmd = detect_pdf_text_tool()
    if not pdftotext_cmd or not pdf_path.exists():
        return ""
    try:
        completed = subprocess.run(
            [pdftotext_cmd, "-f", "1", "-l", str(page_limit), "-layout", str(pdf_path), "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            check=False,
            timeout=30,
        )
    except Exception:
        return ""
    if completed.returncode != 0:
        return ""
    return normalize_space(completed.stdout)


def classify_decision_text(text: str) -> dict[str, Any]:
    normalized = normalize_space(text)
    upper = normalized.upper()
    lower = normalize_search_text(normalized)

    uyusmazlik_turu = "bilinmiyor"
    if "HÜKÜM UYUŞMAZLIĞI" in upper or "HUKUM UYUSMAZLIGI" in upper:
        uyusmazlik_turu = "hukum_uyusmazligi"
    elif "GÖREV UYUŞMAZLIĞI" in upper or "GOREV UYUSMAZLIGI" in upper:
        uyusmazlik_turu = "gorev_uyusmazligi"
    elif "YARGI YOLU UYUŞMAZLIĞI" in upper or "YARGI YOLU" in upper:
        uyusmazlik_turu = "gorev_uyusmazligi"

    uyusmazlik_polaritesi = "bilinmiyor"
    if "OLUMLU GÖREV UYUŞMAZLIĞI" in upper or "OLUMLU HÜKÜM UYUŞMAZLIĞI" in upper:
        uyusmazlik_polaritesi = "olumlu"
    elif "OLUMSUZ GÖREV UYUŞMAZLIĞI" in upper or "OLUMSUZ HÜKÜM UYUŞMAZLIĞI" in upper:
        uyusmazlik_polaritesi = "olumsuz"

    yargi_kollari: list[str] = []
    branch_patterns = (
        ("adli", ("adli yargi", "iş mahkemesi", "asliye hukuk", "ceza mahkemesi", "hukuk mahkemesi")),
        ("idari", ("idari yargi", "idare mahkemesi", "idare mahkemesinde", "idare mahkemesi karari")),
        ("vergi", ("vergi mahkemesi", "vergi yargi", "vergi yargisi")),
        ("askeri", ("askeri yargi", "askeri mahkeme", "askeri yuksek")),
    )
    for branch_key, needles in branch_patterns:
        if any(needle in lower for needle in needles):
            yargi_kollari.append(branch_key)

    sonuc_yargi_kolu = ""
    summary_patterns = (
        ("adli", re.compile(r"ADL[İI]\s+YARGI\s+YER[İI]NDE\s+g[öo]r[üu]lmesi", re.IGNORECASE)),
        ("idari", re.compile(r"[İI]DAR[İI]\s+YARGI\s+YER[İI]NDE\s+g[öo]r[üu]lmesi", re.IGNORECASE)),
        ("vergi", re.compile(r"VERG[İI]\s+YARGI\s+YER[İI]NDE\s+g[öo]r[üu]lmesi|VERG[İI]\s+MAHKEMES[İI]", re.IGNORECASE)),
        ("askeri", re.compile(r"ASKER[İI]\s+YARGI\s+YER[İI]NDE\s+g[öo]r[üu]lmesi", re.IGNORECASE)),
    )
    for branch_key, pattern in summary_patterns:
        if pattern.search(normalized):
            sonuc_yargi_kolu = branch_key
            break

    excerpt = normalized[:800]
    return {
        "uyusmazlik_turu": uyusmazlik_turu,
        "uyusmazlik_polaritesi": uyusmazlik_polaritesi,
        "yargi_kollari": yargi_kollari,
        "sonuc_yargi_kolu": sonuc_yargi_kolu,
        "ozet_excerpt": excerpt,
        "text_extracted": bool(normalized),
    }


def extract_pdf_classification(pdf_path: Path) -> dict[str, Any]:
    text = extract_text_from_pdf(pdf_path)
    return classify_decision_text(text)


def extract_form_state(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    payload: dict[str, str] = {}
    for element in soup.select("input[name]"):
        input_type = element.get("type", "").lower()
        name = element.get("name", "")
        if input_type in {"hidden", "text"}:
            payload[name] = element.get("value", "")
        elif input_type == "checkbox" and element.has_attr("checked"):
            payload[name] = element.get("value", "on")

    checked_radio = soup.select_one('input[type="radio"][name="rblSearchScope"][checked]')
    payload["rblSearchScope"] = checked_radio.get("value", "All") if checked_radio else "All"
    return payload


def build_postback_payload(state: dict[str, str], *, event_argument: str, event_target: str = "GridView1") -> dict[str, str]:
    payload = dict(state)
    payload["__EVENTTARGET"] = event_target
    payload["__EVENTARGUMENT"] = event_argument
    payload.pop("btnSearch", None)
    return payload


def parse_results_page(html: str, *, page_url: str = LIST_URL) -> tuple[list[dict[str, Any]], int]:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("#GridView1")
    if table is None:
        return [], 0

    current_page = 1
    current_page_node = table.select_one(".current-page span")
    if current_page_node is not None and current_page_node.get_text(strip=True).isdigit():
        current_page = int(current_page_node.get_text(strip=True))

    items: list[dict[str, Any]] = []
    for row in table.select("tr"):
        cells = row.select("td")
        if len(cells) != 4:
            continue
        esas_no = normalize_space(cells[0].get_text(" ", strip=True))
        karar_no = normalize_space(cells[1].get_text(" ", strip=True))
        karar_tarihi = normalize_space(cells[2].get_text(" ", strip=True))
        link = row.select_one('a[href*="Uploads/"]')
        if not esas_no or not karar_no or link is None:
            continue
        pdf_url = urljoin(page_url, link.get("href", "").strip())
        doc_id = build_doc_id(esas_no, karar_no)
        year = esas_no.split("/", 1)[0] if "/" in esas_no else ""
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "esas_no": esas_no,
                "karar_no": karar_no,
                "decision_year": year,
                "karar_tarihi_raw": karar_tarihi,
                "karar_tarihi": to_iso_date(karar_tarihi),
                "title": f"Uyusmazlik Mahkemesi Karari {esas_no} / {karar_no}",
                "pdf_url": pdf_url,
                "source_url": page_url,
                "page_number": current_page,
            }
        )

    return items, current_page


def postback_from_state(state: dict[str, str], *, event_argument: str) -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "POST",
        LIST_URL,
        data=build_postback_payload(state, event_argument=event_argument),
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    return response.text


def detect_total_pages(initial_state: dict[str, str]) -> int:
    html = postback_from_state(initial_state, event_argument="Page$Last")
    _, current_page = parse_results_page(html)
    return current_page or 1


def collect_all_items(*, limit: int = 0) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]], set[int], int]:
    initial_html = fetch_initial_page()
    state = extract_form_state(initial_html)
    first_page_items, current_page = parse_results_page(initial_html)
    total_pages = detect_total_pages(state)

    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    page_to_items: dict[int, list[dict[str, Any]]] = {}
    failed_pages: set[int] = set()

    def add_items(items: list[dict[str, Any]], page_number: int) -> None:
        page_bucket: list[dict[str, Any]] = []
        for item in items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered_ids.add(item["doc_id"])
            discovered.append(item)
            page_bucket.append(item)
            if limit and len(discovered) >= limit:
                break
        page_to_items[page_number] = page_bucket

    add_items(first_page_items, current_page or 1)
    if limit and len(discovered) >= limit:
        return discovered, page_to_items, failed_pages, total_pages

    current_html = initial_html
    for page_number in range(2, total_pages + 1):
        time.sleep(PAGE_DELAY)
        try:
            current_html = postback_from_state(extract_form_state(current_html), event_argument=f"Page${page_number}")
            items, resolved_page = parse_results_page(current_html)
        except Exception as exc:
            log.warning("Uyusmazlik page fetch failed: %s | %s", page_number, exc)
            failed_pages.add(page_number)
            continue
        if resolved_page != page_number or not items:
            failed_pages.add(page_number)
            continue
        add_items(items, page_number)
        terminal.progress("listeleme", current=page_number, total=total_pages, discovered=len(discovered))
        if limit and len(discovered) >= limit:
            break

    return discovered, page_to_items, failed_pages, total_pages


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
        item["pdf_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        stream=True,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    content = response.content
    extension = detect_download_extension(content, response.headers.get("Content-Type", ""), item["pdf_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "uyusmazlik",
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
    artifact_stem = f"uyusmazlik__{slugify(item['esas_no'])}__{slugify(item['karar_no'])}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_status = str(meta_payload.get("artifact_status") or ("dry_run" if meta_payload.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing_artifact is not None or previous_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "bytes_written": 0}

    if existing_artifact is not None and not dry_run and not hash_registry.has_changed(existing_artifact, doc_id):
        classification = extract_pdf_classification(existing_artifact)
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(existing_artifact),
                "saved_at": datetime.now().isoformat(),
                "artifact_status": "existing",
                "saved_extension": existing_artifact.suffix.lower(),
                "classification": classification,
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

    dl = download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    artifact_status = str(dl["status"])
    payload = dict(item)
    classification: dict[str, Any] = {}
    saved_path = dl.get("saved_path", "")
    if saved_path:
        classification = extract_pdf_classification(Path(saved_path))
    payload.update(
        {
            "saved_path": saved_path,
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": dl.get("saved_extension", ""),
            "classification": classification,
        }
    )
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = dl.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = dl.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": int(dl.get("bytes_written", 0))}


def build_coverage(*, page_to_items: dict[int, list[dict[str, Any]]], results: list[dict[str, Any]], failed_pages: set[int]) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page_number in sorted(set(page_to_items) | failed_pages):
        items = page_to_items.get(page_number, [])
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"uyusmazlik:page:{page_number}",
                source_label=f"Uyusmazlik Page {page_number}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=page_number in failed_pages or any(result["status"] == "error" for result in page_results),
                extra={"page_number": page_number, "document_count": len(items)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Uyusmazlik Mahkemesi karar indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N karari isle")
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

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=50)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=50)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="pages")
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="uyusmazlik", unit_key="uyusmazlik", unit_label="Uyusmazlik Mahkemesi Kararlari")
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    terminal.info("listeleme basladi", workers=args.workers, dry_run=args.dry_run, limit=args.limit or None)
    try:
        discovered, page_to_items, failed_pages, total_pages = collect_all_items(limit=args.limit)
    except Exception as exc:
        log.error("Uyusmazlik listeleme basarisiz: %s", exc)
        write_error_event({"source": "uyusmazlik", "code": "listing_failed", "message": str(exc)})
        return

    terminal.info("listeleme tamamlandi", bulunan=len(discovered), toplam_sayfa=total_pages, basarisiz=len(failed_pages))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Uyusmazlik item process failed: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "uyusmazlik", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("Uyusmazlik item process failed: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "uyusmazlik", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(page_to_items=page_to_items, results=results, failed_pages=failed_pages):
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
            "esas_no": item["esas_no"],
            "karar_no": item["karar_no"],
            "karar_tarihi": item["karar_tarihi"],
            "decision_year": item["decision_year"],
            "pdf_url": item["pdf_url"],
            "page_number": item["page_number"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(entry["doc_id"], source="uyusmazlik", unit_key="uyusmazlik", unit_label="Uyusmazlik Mahkemesi Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="uyusmazlik", unit_key="uyusmazlik", unit_label="Uyusmazlik Mahkemesi Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="uyusmazlik",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{"unit_key": "uyusmazlik", "unit_label": "Uyusmazlik Mahkemesi Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "uyusmazlik",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_pages) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "dry_run": args.dry_run},
            "scope": {
                "unit_type": "discovery_page",
                "units_total": total_pages,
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

    log.info("Uyusmazlik tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s", len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count)
    terminal.summary("calistirma tamamlandi", belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
