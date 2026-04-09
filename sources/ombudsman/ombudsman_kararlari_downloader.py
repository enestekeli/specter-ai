#!/usr/bin/env python3
"""Kamu Denetçiliği Kurumu (Ombudsman) Kararları İndirici

Kamu Denetçiliği Kurumu'nun karar arşivini (PDF) indirir.

Kaynak: https://kararlar.ombudsman.gov.tr/Arama/Index
Kapsam: 2013–günümüz (14.600+ karar)

API şeması:
  POST https://kararlar.ombudsman.gov.tr/Arama/IndexPaging
  DataTables formatında sayfalama; length=50 ile ~293 sayfa.
  Her kayıt: id, sikayeT_NO, karaR_TARIH, karaR_YAYIN_URL, karaR_TURU,
             evraK_KONU, sikayeT_EDILEN_KURUM, evraK_ID, ...

PDF URL: https://kararlar.ombudsman.gov.tr/Arama/Download?url={karaR_YAYIN_URL}&tarih={karaR_TARIH}
"""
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
from urllib.parse import quote

import requests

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

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

BASE_URL = "https://kararlar.ombudsman.gov.tr"
API_URL = BASE_URL + "/Arama/IndexPaging"
DOWNLOAD_URL = BASE_URL + "/Arama/Download"

OUT_DIR = Path("data/raw/ombudsman_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_ombudsman.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_ombudsman.json")
COVERAGE_REPORT_FILE = Path("data/registry/ombudsman_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/ombudsman_manifest_state.json")
LOG_FILE = Path("logs/scrapers/ombudsman_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("OMBUDSMAN_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("OMBUDSMAN_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("OMBUDSMAN_PAGE_DELAY", "0.4"))
PDF_DELAY = float(os.getenv("OMBUDSMAN_PDF_DELAY", "0.2"))
PAGE_SIZE = 50  # DataTables sayfa boyutu

# DataTables sütun tanımları (API'nin beklediği format)
_DT_COLUMNS = [
    ("sikayeT_NO",         True,  True),
    ("karaR_TARIH",        True,  True),
    ("karaR_TURU",         True,  True),
    ("evraK_KONU",         True,  True),
    ("sikayeT_EDILEN_KURUM", True, True),
    ("evraK_ID",           True,  True),
]

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("ombudsman", throttle_seconds=0.4)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _build_ombudsman_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": BASE_URL + "/Arama/Index",
        "Origin": BASE_URL,
        "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
    })
    return session


def get_session() -> requests.Session:
    return get_thread_session("ombudsman_kararlari", builder=_build_ombudsman_session)


def post_api(payload: dict[str, Any]) -> dict[str, Any]:
    session = get_session()
    resp = request_with_retry(
        session, "POST", API_URL,
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=0.75,
        data=payload,
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ---------------------------------------------------------------------------

def build_dt_payload(
    start: int,
    length: int,
    *,
    kararTuru: str = "",
    basnoyil: str = "",
) -> dict[str, Any]:
    """DataTables POST gövdesi — Ombudsman formatı."""
    payload: dict[str, Any] = {
        "order[0][column]": "0",
        "order[0][dir]": "desc",
        "start": str(start),
        "length": str(length),
        "search[value]": "",
        "search[regex]": "false",
        # Filtreler
        "basbas": "",
        "basbit": "",
        "basnoyil": basnoyil,
        "basnosayi": "",
        "sikayetkonu": "",
        "konuidarekelimeleri": "",
        "karbas": "",
        "karbit": "",
        "kararTuru": kararTuru,
        "evrakkonu": "",
        "ortakalankelimeleri": "",
    }
    draw = start // length + 1
    payload["draw"] = str(draw)
    for idx, (col_data, searchable, orderable) in enumerate(_DT_COLUMNS):
        payload[f"columns[{idx}][data]"] = col_data
        payload[f"columns[{idx}][name]"] = ""
        payload[f"columns[{idx}][searchable]"] = "true" if searchable else "false"
        payload[f"columns[{idx}][orderable]"] = "true" if orderable else "false"
        payload[f"columns[{idx}][search][value]"] = ""
        payload[f"columns[{idx}][search][regex]"] = "false"
    return payload


def _parse_sikayet_no(sikayet_no: str) -> tuple[str, str]:
    """'2026/4092' → ('2026', '4092')"""
    m = re.match(r"(\d{4})[/\-](\d+)", sikayet_no or "")
    if m:
        return m.group(1), m.group(2)
    return "", ""


def item_id(sikayet_no: str) -> str:
    """'2026/4092' → 'ombudsman_2026_04092'"""
    year, no = _parse_sikayet_no(sikayet_no)
    if year and no:
        return f"ombudsman_{year}_{no.zfill(5)}"
    safe = re.sub(r"[^\w]", "_", sikayet_no or "unknown")
    return f"ombudsman_{safe}"


def build_pdf_url(karar_yayin_url: str, karar_tarih: str) -> str:
    """
    karaR_YAYIN_URL: '20260209\\293814\\Yayin\\Karar-2026-4092.pdf'
    karaR_TARIH:     '2026-03-04T18:07:37.807449'
    → https://kararlar.ombudsman.gov.tr/Arama/Download?url=...&tarih=...
    """
    encoded_url = quote(karar_yayin_url, safe="")
    encoded_tarih = quote(karar_tarih, safe="")
    return f"{DOWNLOAD_URL}?url={encoded_url}&tarih={encoded_tarih}"


def parse_record(raw: dict[str, Any]) -> dict[str, Any]:
    """Tek bir API kaydını normalize eder."""
    sikayet_no = str(raw.get("sikayeT_NO", "") or "").strip()
    karar_no = str(raw.get("karaR_NO", "") or "").strip()
    karar_tarih = str(raw.get("karaR_TARIH", "") or "").strip()
    karar_yayin_url = str(raw.get("karaR_YAYIN_URL", "") or "").strip()
    karar_turu = str(raw.get("karaR_TURU", "") or "").strip()
    evrak_konu = str(raw.get("evraK_KONU", "") or "").strip()
    sikayet_edilen_kurum = str(raw.get("sikayeT_EDILEN_KURUM", "") or "").strip()
    sikayet_konu = str(raw.get("sikayeT_KONU", "") or "").strip()
    sikayet_alt_konu = str(raw.get("sikayeT_ALT_KONU", "") or "").strip()
    sikayet_tarih = str(raw.get("sikayeT_TARIH", "") or "").strip()

    doc_id = item_id(sikayet_no)
    year, _ = _parse_sikayet_no(sikayet_no)

    # Karar tarihi: ISO datetime'dan sadece tarih kısmını al
    karar_date = karar_tarih[:10] if karar_tarih else ""

    pdf_url = ""
    if karar_yayin_url and karar_tarih:
        pdf_url = build_pdf_url(karar_yayin_url, karar_tarih)

    title = f"Ombudsman Kararı {sikayet_no}"
    if evrak_konu:
        title += f" — {evrak_konu[:100]}"

    return {
        "item_id": doc_id,
        "doc_id": doc_id,
        "sikayet_no": sikayet_no,
        "karar_no": karar_no,
        "yil": year,
        "karar_tarih": karar_date,
        "karar_tarih_full": karar_tarih,
        "karar_turu": karar_turu,
        "evrak_konu": evrak_konu,
        "sikayet_edilen_kurum": sikayet_edilen_kurum,
        "sikayet_konu": sikayet_konu,
        "sikayet_alt_konu": sikayet_alt_konu,
        "sikayet_tarih": sikayet_tarih[:10] if sikayet_tarih else "",
        "karar_yayin_url": karar_yayin_url,
        "pdf_url": pdf_url,
        "title": title,
        "raw_id": int(raw.get("id") or 0),
        "evrak_id": int(raw.get("evraK_ID") or 0),
    }


# ---------------------------------------------------------------------------
# Listeleme
# ---------------------------------------------------------------------------

def collect_all_items(
    *,
    year_filter: str = "",
    limit: int = 0,
) -> list[dict[str, Any]]:
    """Tüm kararları API'den sayfa sayfa toplar."""
    all_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    start = 0

    # Toplam sayı için ilk sayfa
    payload = build_dt_payload(0, PAGE_SIZE, basnoyil=year_filter)
    try:
        data = post_api(payload)
    except Exception as exc:
        log.error("İlk sayfa alınamadı: %s", exc)
        raise

    records_total: int = int(data.get("recordsTotal", 0))
    terminal.info("toplam kayit", records_total=records_total)

    def _process_page(data: dict[str, Any]) -> list[dict[str, Any]]:
        page_items = []
        for raw in data.get("data", []):
            item = parse_record(raw)
            if item["doc_id"] in seen_ids:
                continue
            if year_filter and item["yil"] != year_filter:
                continue
            seen_ids.add(item["doc_id"])
            page_items.append(item)
        return page_items

    all_items.extend(_process_page(data))
    start = PAGE_SIZE

    while start < records_total:
        if limit and len(all_items) >= limit:
            break
        time.sleep(PAGE_DELAY)
        payload = build_dt_payload(start, PAGE_SIZE, basnoyil=year_filter)
        try:
            data = post_api(payload)
        except Exception as exc:
            log.warning("Sayfa alınamadı (start=%s): %s", start, exc)
            break
        page_items = _process_page(data)
        if not page_items:
            break
        all_items.extend(page_items)
        terminal.progress(
            "listeleme",
            current=len(all_items),
            total=records_total,
        )
        start += PAGE_SIZE

    if limit:
        all_items = all_items[:limit]
    return all_items


# ---------------------------------------------------------------------------
# İndirme
# ---------------------------------------------------------------------------

def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def find_existing_artifact(base_stem: str) -> Path | None:
    candidates = sorted(p for p in OUT_DIR.glob(f"{base_stem}.*") if p.is_file())
    return candidates[0] if candidates else None


def download_pdf(
    item: dict[str, Any],
    *,
    artifact_stem: str,
    hash_registry: HashRegistry,
) -> dict[str, Any]:
    if not item["pdf_url"]:
        raise ValueError("PDF URL yok — karaR_YAYIN_URL boş olabilir")
    session = get_session()
    time.sleep(PDF_DELAY)
    resp = request_with_retry(
        session, "GET", item["pdf_url"],
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=0.75,
        stream=True,
    )
    resp.raise_for_status()
    content = resp.content
    ext = detect_download_extension(content, resp.headers.get("content-type", ""), item["pdf_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{ext}"
    temp_path = final_path.with_suffix(ext + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path, item["doc_id"], "ombudsman", path_hint=str(final_path),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": ext,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ext,
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    sikayet_safe = re.sub(r"[^\w]", "_", item["sikayet_no"])
    artifact_stem = f"ombudsman_{sikayet_safe}__{item['karar_tarih']}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    existing = find_existing_artifact(artifact_stem)

    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    prev_status = str(meta.get("artifact_status") or ("dry_run" if meta.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing or prev_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing is not None, "item": item, "bytes_written": 0}

    if existing and not dry_run and not hash_registry.has_changed(existing, doc_id):
        payload = {
            **item,
            "saved_path": str(existing),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": "existing",
            "saved_extension": existing.suffix,
        }
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    if dry_run:
        payload = {
            **item,
            "saved_path": str(OUT_DIR / f"{artifact_stem}.pdf"),
            "saved_at": datetime.now().isoformat(),
            "dry_run": True,
        }
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    try:
        dl = download_pdf(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    except Exception as exc:
        log.error("PDF indirilemedi: %s | %s", doc_id, exc)
        write_error_event({
            "source": "ombudsman", "code": "download_failed",
            "doc_id": doc_id, "pdf_url": item.get("pdf_url", ""),
            "message": str(exc),
        })
        return {"status": "error", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_status = dl["status"]
    payload = {
        **item,
        "saved_path": dl.get("saved_path", ""),
        "saved_at": datetime.now().isoformat(),
        "artifact_status": artifact_status,
        "saved_extension": dl.get("saved_extension", ""),
    }
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = dl.get("duplicate_of_item_id", "")

    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {
        "status": artifact_status,
        "had_artifact": artifact_status == "downloaded",
        "item": item,
        "bytes_written": int(dl.get("bytes_written", 0)),
    }


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------

def build_coverage(*, discovered: list[dict[str, Any]], results: list[dict[str, Any]]) -> list[CoverageEntry]:
    result_by_id = {r["item"]["doc_id"]: r for r in results if r.get("item")}
    years: dict[str, list[dict[str, Any]]] = {}
    for item in discovered:
        yr = item["yil"] or "unknown"
        years.setdefault(yr, []).append(item)

    entries: list[CoverageEntry] = []
    for yr in sorted(years, reverse=True):
        items = years[yr]
        page_results = [result_by_id[i["doc_id"]] for i in items if i["doc_id"] in result_by_id]
        entries.append(CoverageEntry(
            source_key=f"ombudsman:{yr}",
            source_label=f"Ombudsman {yr}",
            expected_count=len(items),
            parsed_count=len(items),
            ok=sum(1 for r in page_results if r["status"] == "downloaded"),
            skip=sum(1 for r in page_results if r["status"] in {"skip", "dry_run"}),
            duplicate=sum(1 for r in page_results if r["status"] == "duplicate"),
            fail=sum(1 for r in page_results if r["status"] == "error"),
            has_failures=any(r["status"] == "error" for r in page_results),
            extra={"year": yr, "karar_count": len(items)},
        ))
    return entries


# ---------------------------------------------------------------------------
# Argparse + main
# ---------------------------------------------------------------------------

def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.year])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Kamu Denetçiliği Kurumu kararları indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kararı işle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry'yi sıfırla")
    parser.add_argument("--year", default="", help="Sadece belirtilen başvuru yılını işle (örn: 2024)")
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
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="years")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="ombudsman",
        unit_key="ombudsman",
        unit_label="Ombudsman Kararları",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    # --- Listeleme ---
    terminal.info(
        "listeleme basladi",
        year=args.year or "tumu",
        workers=args.workers,
        dry_run=args.dry_run,
        limit=args.limit or None,
    )
    try:
        discovered = collect_all_items(year_filter=args.year, limit=args.limit)
    except Exception as exc:
        log.error("Listeleme başarısız: %s", exc)
        write_error_event({"source": "ombudsman", "code": "listing_failed", "message": str(exc)})
        return

    terminal.info(
        "listeleme tamamlandi",
        bulunan=len(discovered),
    )

    # --- PDF indirme ---
    results: list[dict[str, Any]] = []

    if args.workers <= 1:
        for idx, item in enumerate(discovered, 1):
            try:
                results.append(
                    process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run)
                )
            except Exception as exc:
                log.error("Item işlenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({
                    "source": "ombudsman", "code": "item_process_failed",
                    "doc_id": item["doc_id"], "message": str(exc),
                })
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress(
                "kararlar",
                current=idx,
                total=len(discovered),
                force=idx == len(discovered),
                durum=results[-1]["status"],
            )
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(
                    process_item, item,
                    checkpoint=checkpoint,
                    hash_registry=hash_registry,
                    dry_run=args.dry_run,
                ): item
                for item in discovered
            }
            completed = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("Item işlenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({
                        "source": "ombudsman", "code": "item_process_failed",
                        "doc_id": item["doc_id"], "message": str(exc),
                    })
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress(
                    "kararlar",
                    current=completed,
                    total=len(discovered),
                    force=completed == len(discovered),
                )

    # --- Coverage ---
    for entry in build_coverage(discovered=discovered, results=results):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for r in results if r["status"] == "downloaded")
    skipped = sum(1 for r in results if r["status"] == "skip")
    duplicates = sum(1 for r in results if r["status"] == "duplicate")
    failed = sum(1 for r in results if r["status"] == "error")
    dry_run_count = sum(1 for r in results if r["status"] == "dry_run")
    bytes_written = sum(int(r.get("bytes_written", 0)) for r in results)

    # --- Manifest ---
    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"],
            "yil": item["yil"],
            "sikayet_no": item["sikayet_no"],
            "karar_tarih": item["karar_tarih"],
            "karar_turu": item["karar_turu"],
            "sikayet_edilen_kurum": item["sikayet_edilen_kurum"],
            "pdf_url": item["pdf_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope = is_full_scope_run(args)

    if full_scope:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(
                entry["doc_id"], source="ombudsman", unit_key="ombudsman",
                unit_label="Ombudsman Kararları", title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"], source="ombudsman", unit_key="ombudsman",
                unit_label="Ombudsman Kararları", title=entry.get("title", ""),
            )
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    # --- Artifact dosyaları ---
    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="ombudsman",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{
                "unit_key": "ombudsman",
                "unit_label": "Ombudsman Kararları",
                "document_count": len(manifest_entries),
                "documents": manifest_entries,
            }],
            generated_at=run_finished_at.isoformat(),
        ),
    )

    status = "partial" if failed else "success"
    write_run_summary(
        OUT_DIR,
        {
            "source": "ombudsman",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": status,
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "year": args.year or None,
            },
            "scope": {
                "unit_type": "year",
                "units_total": len({item["yil"] or "unknown" for item in discovered}),
                "units_processed": len({item["yil"] or "unknown" for item in discovered}),
                "units_failed": 0,
            },
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "bytes_written": bytes_written,
            },
            "coverage": {
                "status_counts": {
                    "tam": sum(1 for e in coverage_report.entries() if e.coverage_status == "tam"),
                    "eksik": sum(1 for e in coverage_report.entries() if e.coverage_status == "eksik"),
                    "fazla": sum(1 for e in coverage_report.entries() if e.coverage_status == "fazla"),
                    "bos_parse": sum(1 for e in coverage_report.entries() if e.coverage_status == "bos_parse"),
                    "hata": sum(1 for e in coverage_report.entries() if e.coverage_status == "hata"),
                },
            },
            "artifacts": {
                "coverage_report": "coverage_report.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "global",
                "manifest_state_updated": full_scope,
            },
        },
    )

    log.info(
        "Ombudsman tamamlandi | karar=%s ok=%s skip=%s dup=%s fail=%s dry=%s bytes=%s",
        len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count, bytes_written,
    )
    terminal.summary(
        "calistirma tamamlandi",
        karar=len(discovered),
        ok=downloaded_ok,
        skip=skipped,
        duplicate=duplicates,
        fail=failed,
        dry_run=dry_run_count,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
