#!/usr/bin/env python3
"""Sayistay daire, temyiz ve genel kurul karar indirici."""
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


BASE_URL = "https://www.sayistay.gov.tr"
SEED_SOURCES: list[dict[str, Any]] = [
    {
        "key": "daire",
        "label": "Sayistay Daire Kararlari",
        "landing_url": BASE_URL + "/KararlarDaire",
        "datatable_url": BASE_URL + "/KararlarDaire/DataTablesList",
        "detail_url_template": BASE_URL + "/KararlarDaire/Detay/{id}/",
        "form_prefix": "KararlarDaireAra",
        "search_field": "WEBKARARMETNI",
        "order_column": "1",
        "order_dir": "desc",
        "columns": [
            ("YARGILAMADAIRESI", False),
            ("KARARTRH", True),
            ("KARARNO", True),
            ("YARGILAMADAIRESI", True),
            ("WEBKARARMETNI", False),
        ],
    },
    {
        "key": "temyiz",
        "label": "Sayistay Temyiz Kurulu Kararlari",
        "landing_url": BASE_URL + "/KararlarTemyiz",
        "datatable_url": BASE_URL + "/KararlarTemyiz/DataTablesList",
        "detail_url_template": BASE_URL + "/KararlarTemyiz/Detay/{id}/",
        "form_prefix": "KararlarTemyizAra",
        "search_field": "TEMYIZKARAR",
        "order_column": "1",
        "order_dir": "desc",
        "columns": [
            ("TEMYIZTUTANAKTARIHI", False),
            ("TEMYIZTUTANAKTARIHI", True),
            ("ILAMDAIRESI", True),
            ("TEMYIZKARAR", False),
        ],
    },
    {
        "key": "genel_kurul",
        "label": "Sayistay Genel Kurul Kararlari",
        "landing_url": BASE_URL + "/KararlarGenelKurul",
        "datatable_url": BASE_URL + "/KararlarGenelKurul/DataTablesList",
        "detail_url_template": BASE_URL + "/KararlarGenelKurul/Detay/{id}/",
        "form_prefix": "KararlarGenelKurulAra",
        "search_field": "KARARTAMAMI",
        "order_column": "2",
        "order_dir": "desc",
        "columns": [
            ("KARARNO", False),
            ("KARARNO", True),
            ("KARARTARIH", True),
            ("KARAROZETI", False),
            ("Id", False),
        ],
    },
]

OUT_DIR = Path("data/raw/kararlar/sayistay")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_sayistay.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_sayistay.json")
COVERAGE_REPORT_FILE = Path("data/registry/sayistay_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/sayistay_manifest_state.json")
LOG_FILE = Path("logs/scrapers/sayistay_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("SAYISTAY_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("SAYISTAY_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("SAYISTAY_PAGE_DELAY", "0.12"))
DOC_DELAY = float(os.getenv("SAYISTAY_DOC_DELAY", "0.08"))
PAGE_SIZE = 50

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("sayistay", throttle_seconds=0.4)


def _build_sayistay_session() -> requests.Session:
    session = build_session(pool_connections=6, pool_maxsize=12)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": BASE_URL,
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("sayistay_kararlari", builder=_build_sayistay_session)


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


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def to_iso_date(value: str) -> str:
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", value.strip())
    if not match:
        return ""
    day, month, year = match.groups()
    return f"{year}-{month}-{day}"


def fetch_html(url: str, *, referer: str = "") -> str:
    session = get_session()
    headers = {"Referer": referer or url}
    response = request_with_retry(
        session,
        "GET",
        url,
        headers=headers,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    return response.text


def extract_form_payload(html: str, *, form_prefix: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    form = soup.select_one(f"form[id='frm{form_prefix}']")
    payload: dict[str, str] = {}
    if form is None:
        return payload
    for element in form.select("input[name], select[name]"):
        name = element.get("name", "")
        if not name:
            continue
        payload[name] = element.get("value", "")
    return payload


def build_datatables_payload(source: dict[str, Any], form_payload: dict[str, str], *, start: int, length: int) -> dict[str, str]:
    payload = dict(form_payload)
    payload["draw"] = str(start // length + 1)
    payload["start"] = str(start)
    payload["length"] = str(length)
    payload["search[value]"] = ""
    payload["search[regex]"] = "false"
    payload["order[0][column]"] = source["order_column"]
    payload["order[0][dir]"] = source["order_dir"]
    for idx, (data_key, orderable) in enumerate(source["columns"]):
        payload[f"columns[{idx}][data]"] = data_key
        payload[f"columns[{idx}][name]"] = ""
        payload[f"columns[{idx}][searchable]"] = "true"
        payload[f"columns[{idx}][orderable]"] = "true" if orderable else "false"
        payload[f"columns[{idx}][search][value]"] = ""
        payload[f"columns[{idx}][search][regex]"] = "false"
    return payload


def post_datatables(source: dict[str, Any], form_payload: dict[str, str], *, start: int) -> dict[str, Any]:
    session = get_session()
    payload = build_datatables_payload(source, form_payload, start=start, length=PAGE_SIZE)
    response = request_with_retry(
        session,
        "POST",
        source["datatable_url"],
        data=payload,
        headers={"Referer": source["landing_url"], "Origin": BASE_URL, "X-Requested-With": "XMLHttpRequest"},
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    return response.json()


def parse_daire_record(raw: dict[str, Any]) -> dict[str, Any]:
    record_id = int(raw.get("Id") or 0)
    karar_no = normalize_space(str(raw.get("KARARNO") or ""))
    ilam_no = normalize_space(str(raw.get("ILAMNO") or ""))
    metin = normalize_space(str(raw.get("WEBKARARMETNI") or ""))
    karar_tarihi = to_iso_date(str(raw.get("KARARTRH") or ""))
    daire = str(raw.get("YARGILAMADAIRESI") or "")
    konu = normalize_space(str(raw.get("WEBKARARKONUSU") or ""))
    doc_id = f"sayistay_daire_{record_id}"
    return {
        "item_id": doc_id,
        "doc_id": doc_id,
        "category": "daire",
        "category_label": "Sayistay Daire Kararlari",
        "record_type": "detail_html",
        "title": f"Daire {daire} Karari {karar_no}".strip(),
        "detail_id": record_id,
        "karar_no": karar_no,
        "ilam_no": ilam_no,
        "karar_tarihi": karar_tarihi,
        "year": karar_tarihi[:4],
        "daire": daire,
        "konu": konu,
        "summary_text": metin,
        "detail_url": SEED_SOURCES[0]["detail_url_template"].format(id=record_id),
        "source_url": SEED_SOURCES[0]["landing_url"],
    }


def parse_temyiz_record(raw: dict[str, Any]) -> dict[str, Any]:
    record_id = int(raw.get("Id") or 0)
    karar_tarihi = to_iso_date(str(raw.get("TEMYIZTUTANAKTARIHI") or ""))
    ilam_dairesi = str(raw.get("ILAMDAIRESI") or "")
    metin = normalize_space(str(raw.get("TEMYIZKARAR") or ""))
    doc_id = f"sayistay_temyiz_{record_id}"
    return {
        "item_id": doc_id,
        "doc_id": doc_id,
        "category": "temyiz",
        "category_label": "Sayistay Temyiz Kurulu Kararlari",
        "record_type": "detail_html",
        "title": f"Temyiz Kurulu Karari {record_id}",
        "detail_id": record_id,
        "karar_no": "",
        "ilam_no": "",
        "karar_tarihi": karar_tarihi,
        "year": karar_tarihi[:4],
        "daire": ilam_dairesi,
        "konu": "",
        "summary_text": metin,
        "detail_url": SEED_SOURCES[1]["detail_url_template"].format(id=record_id),
        "source_url": SEED_SOURCES[1]["landing_url"],
    }


def parse_genel_kurul_record(raw: dict[str, Any]) -> dict[str, Any]:
    record_id = int(raw.get("Id") or 0)
    karar_no = normalize_space(str(raw.get("KARARNO") or ""))
    karar_ek = normalize_space(str(raw.get("KARAREK") or ""))
    karar_tarihi = to_iso_date(str(raw.get("KARARTARIH") or ""))
    metin = normalize_space(str(raw.get("KARAROZETI") or raw.get("KARARTAMAMI") or ""))
    doc_id = f"sayistay_genel_kurul_{record_id}"
    title_suffix = f"{karar_no}/{karar_ek}".strip("/") if karar_ek else karar_no
    return {
        "item_id": doc_id,
        "doc_id": doc_id,
        "category": "genel_kurul",
        "category_label": "Sayistay Genel Kurul Kararlari",
        "record_type": "detail_html",
        "title": f"Genel Kurul Karari {title_suffix or record_id}",
        "detail_id": record_id,
        "karar_no": karar_no,
        "ilam_no": karar_ek,
        "karar_tarihi": karar_tarihi,
        "year": karar_tarihi[:4],
        "daire": "",
        "konu": "",
        "summary_text": metin,
        "detail_url": SEED_SOURCES[2]["detail_url_template"].format(id=record_id),
        "source_url": SEED_SOURCES[2]["landing_url"],
    }


def parse_detail_html(html: str, *, detail_url: str, item: dict[str, Any]) -> dict[str, Any]:
    match = re.search(r'<div class="col-3"><b>Karar No</b></div>\s*<div class="col-9">(.*?)</div>', html, re.S)
    karar_no = normalize_space(BeautifulSoup(match.group(1), "html.parser").get_text(" ", strip=True)) if match else item.get("karar_no", "")
    match = re.search(r'<div class="col-3"><b>\s*(?:İlam No|&#x130;lam No)\s*</b></div>\s*<div class="col-9">(.*?)</div>', html, re.S)
    ilam_no = normalize_space(BeautifulSoup(match.group(1), "html.parser").get_text(" ", strip=True)) if match else item.get("ilam_no", "")
    match = re.search(r'<div class="col-3"><b>Konu</b></div>\s*<div class="col-9">(.*?)</div>', html, re.S)
    konu = normalize_space(BeautifulSoup(match.group(1), "html.parser").get_text(" ", strip=True)) if match else item.get("konu", "")
    match = re.search(r'<div class="text-justify" id="metin">(.*?)</div>', html, re.S)
    content_html = match.group(1).strip() if match else ""
    content_text = normalize_space(BeautifulSoup(content_html, "html.parser").get_text(" ", strip=True))
    return {
        "title": item.get("title", ""),
        "karar_no": karar_no,
        "ilam_no": ilam_no,
        "konu": konu,
        "content_html": content_html,
        "content_text": content_text,
        "source_url": detail_url,
    }


def resolve_item(item: dict[str, Any]) -> dict[str, Any]:
    time.sleep(PAGE_DELAY)
    detail = parse_detail_html(fetch_html(item["detail_url"], referer=item["source_url"]), detail_url=item["detail_url"], item=item)
    resolved = dict(item)
    resolved.update(detail)
    return resolved


def collect_all_items(*, category_filter: str = "", limit: int = 0) -> tuple[list[dict[str, Any]], set[str]]:
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_categories: set[str] = set()

    for source in SEED_SOURCES:
        if category_filter and source["key"] != category_filter:
            continue
        try:
            landing_html = fetch_html(source["landing_url"])
            form_payload = extract_form_payload(landing_html, form_prefix=source["form_prefix"])
            first_page = post_datatables(source, form_payload, start=0)
        except Exception as exc:
            log.error("Sayistay list fetch failed: %s | %s", source["key"], exc)
            failed_categories.add(source["key"])
            continue

        total_records = int(first_page.get("recordsFiltered") or first_page.get("recordsTotal") or len(first_page.get("data") or []))
        starts = list(range(0, total_records, PAGE_SIZE))
        for start in starts:
            if start == 0:
                page_data = first_page
            else:
                time.sleep(PAGE_DELAY)
                try:
                    page_data = post_datatables(source, form_payload, start=start)
                except Exception as exc:
                    log.warning("Sayistay page fetch failed: %s start=%s | %s", source["key"], start, exc)
                    failed_categories.add(source["key"])
                    break

            for raw in page_data.get("data") or []:
                if source["key"] == "daire":
                    item = parse_daire_record(raw)
                elif source["key"] == "temyiz":
                    item = parse_temyiz_record(raw)
                else:
                    item = parse_genel_kurul_record(raw)
                try:
                    resolved = resolve_item(item)
                except Exception as exc:
                    log.warning("Sayistay detail resolve failed: %s | %s", item.get("detail_url"), exc)
                    resolved = dict(item)
                if resolved["doc_id"] in discovered_ids:
                    continue
                discovered_ids.add(resolved["doc_id"])
                discovered.append(resolved)
                if limit and len(discovered) >= limit:
                    return discovered, failed_categories
            terminal.progress("listeleme", current=min(start + PAGE_SIZE, total_records), total=total_records, kategori=source["key"], discovered=len(discovered))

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
    <li>Karar Tarihi: {escape(item.get("karar_tarihi", ""))}</li>
    <li>Karar No: {escape(item.get("karar_no", ""))}</li>
    <li>Ilam No: {escape(item.get("ilam_no", ""))}</li>
    <li>Kaynak: <a href="{escape(item.get("detail_url", ""))}">{escape(item.get("detail_url", ""))}</a></li>
  </ul>
  <div>{item.get("content_html", "")}</div>
</body>
</html>
"""
    return html.encode("utf-8")


def write_html_resource(item: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    final_path = OUT_DIR / f"{artifact_stem}.html"
    temp_path = final_path.with_suffix(".html.download")
    atomic_write_bytes(temp_path, build_html_artifact(item))
    result = hash_registry.check_and_register(temp_path, item["doc_id"], "sayistay", path_hint=str(final_path))
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": ".html",
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ".html",
    }


def process_item(item: dict[str, Any], *, checkpoint: Checkpoint, hash_registry: HashRegistry, dry_run: bool) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{item['category']}__{item.get('year') or 'na'}__{item['detail_id']}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_status = str(meta_payload.get("artifact_status") or ("dry_run" if meta_payload.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing_artifact is not None or previous_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "bytes_written": 0}

    if existing_artifact is not None and not dry_run and not hash_registry.has_changed(existing_artifact, doc_id):
        payload = dict(item)
        payload.update({"saved_path": str(existing_artifact), "saved_at": datetime.now().isoformat(), "artifact_status": "existing", "saved_extension": existing_artifact.suffix.lower()})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update({"saved_path": str(OUT_DIR / f"{artifact_stem}.html"), "saved_at": datetime.now().isoformat(), "dry_run": True})
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_result = write_html_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    artifact_status = str(artifact_result["status"])
    payload = dict(item)
    payload.update({"saved_path": artifact_result.get("saved_path", ""), "saved_at": datetime.now().isoformat(), "artifact_status": artifact_status, "saved_extension": artifact_result.get("saved_extension", "")})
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
                source_key=f"sayistay:{key}",
                source_label=f"Sayistay {source['label']}",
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
    parser = argparse.ArgumentParser(description="Sayistay karar indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--category", default="", choices=[""] + category_keys, help=f"Sadece belirtilen Sayistay kategorisini isle: {category_keys}")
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
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="sayistay", unit_key="sayistay", unit_label="Sayistay Kararlari")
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
        log.error("Sayistay listeleme basarisiz: %s", exc)
        write_error_event({"source": "sayistay", "code": "listing_failed", "message": str(exc)})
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
                log.error("Sayistay kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "sayistay", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
                    log.error("Sayistay kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "sayistay", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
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
            "karar_no": item.get("karar_no", ""),
            "ilam_no": item.get("ilam_no", ""),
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
            removed_registry.record_removed(entry["doc_id"], source="sayistay", unit_key="sayistay", unit_label="Sayistay Kararlari", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="sayistay", unit_key="sayistay", unit_label="Sayistay Kararlari", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="sayistay",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{"unit_key": "sayistay", "unit_label": "Sayistay Kararlari", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "sayistay",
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

    log.info("Sayistay tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s", len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count)
    terminal.summary("calistirma tamamlandi", belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
