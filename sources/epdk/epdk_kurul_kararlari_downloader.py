#!/usr/bin/env python3
"""EPDK Kurul Kararları İndirici

Enerji Piyasası Düzenleme Kurumu kurul kararlarını (PDF/Word) indirir.

Kaynak: https://www.epdk.gov.tr
Kapsam: 6 piyasa — Elektrik, Doğal Gaz, Petrol, LPG, Denetim, Enerji Dönüşümü
        Toplam ~127 alt kategori, ~2500+ karar belgesi

Mimari:
  1. Her piyasa sayfasından accordion item'larını (fId) parse et
  2. Her fId için POST /Detay/GetFastAccessList → karar listesi
  3. Her karar için FastAccessDetail[IsFileType==2] → indirilebilir dosya
  4. İndir: GET /Detay/DownloadDocument?id={ContentId}

Dosya tipleri (ContentType): 8=PDF, 9=Excel, 11=Word, 12=PPTX, 7=ZIP
İndirme önceliği: PDF > Word > Excel > diğer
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

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

BASE_URL = "https://www.epdk.gov.tr"
API_FAST_ACCESS = BASE_URL + "/Detay/GetFastAccessList"
DOWNLOAD_URL = BASE_URL + "/Detay/DownloadDocument"

# Piyasa tanımları: key, label, sayfa URL'si
PIYASALAR: list[dict[str, str]] = [
    {
        "key": "elektrik",
        "label": "Elektrik Piyasası",
        "url": "/Detay/Icerik/3-0-39/kurul-kararlari-",
    },
    {
        "key": "dogalgaz",
        "label": "Doğal Gaz Piyasası",
        "url": "/Detay/Icerik/3-0-19/kurul-kararlari",
    },
    {
        "key": "petrol",
        "label": "Petrol Piyasası",
        "url": "/Detay/Icerik/3-0-100/kurul-kararlari",
    },
    {
        "key": "lpg",
        "label": "LPG Piyasası",
        "url": "/Detay/Icerik/3-0-101/kurul-kararlari",
    },
    {
        "key": "denetim",
        "label": "Denetim Kurul Kararları",
        "url": "/Detay/Icerik/3-0-136/kurul-kararlari",
    },
    {
        "key": "enerji",
        "label": "Enerji Dönüşümü",
        "url": "/Detay/Icerik/3-0-206/kurul-kararlari",
    },
]

# ContentType öncelikleri (düşük = daha öncelikli)
CONTENT_TYPE_PRIORITY = {8: 0, 11: 1, 9: 2, 12: 3, 7: 4}
CONTENT_TYPE_LABEL = {8: "PDF", 9: "Excel", 11: "Word", 12: "PPTX", 7: "ZIP"}

OUT_DIR = Path("data/raw/epdk_kurul_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_epdk.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_epdk.json")
COVERAGE_REPORT_FILE = Path("data/registry/epdk_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/epdk_manifest_state.json")
LOG_FILE = Path("logs/scrapers/epdk_kurul_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("EPDK_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("EPDK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("EPDK_PAGE_DELAY", "0.4"))
DOC_DELAY = float(os.getenv("EPDK_DOC_DELAY", "0.2"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("epdk", throttle_seconds=0.4)

# Karar no normalizer: "12799-9" → "12799_9", "5307/2024" → "5307_2024"
_RE_SAFE = re.compile(r"[^\w]")


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _build_epdk_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": BASE_URL,
    })
    return session


def get_session() -> requests.Session:
    return get_thread_session("epdk_kararlari", builder=_build_epdk_session)


def fetch_html(url: str) -> str:
    session = get_session()
    resp = request_with_retry(
        session, "GET", url,
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=0.75,
    )
    resp.raise_for_status()
    return resp.text


def post_fast_access(fid: str) -> dict[str, Any]:
    session = get_session()
    resp = request_with_retry(
        session, "POST", API_FAST_ACCESS,
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=0.75,
        json={"fId": fid},
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    resp.raise_for_status()
    return resp.json()


# ---------------------------------------------------------------------------
# HTML parsing — accordion fId'lerini çıkar
# ---------------------------------------------------------------------------

def parse_accordion_items(html: str) -> list[dict[str, str]]:
    """
    Sayfadaki accordion linklerini parse eder.
    <a data-id="33883" onclick="ShowDetailList(this);">Başvuru</a>
    → [{"fId": "33883", "label": "Başvuru"}, ...]
    """
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, str]] = []
    seen: set[str] = set()

    for tag in soup.find_all(attrs={"data-id": True, "onclick": re.compile(r"ShowDetailList")}):
        fid = str(tag.get("data-id", "")).strip()
        label = tag.get_text(strip=True)
        if fid and fid not in seen:
            seen.add(fid)
            items.append({"fId": fid, "label": label})

    return items


# ---------------------------------------------------------------------------
# Karar item normalize
# ---------------------------------------------------------------------------

def _safe_number(number: str) -> str:
    return _RE_SAFE.sub("_", number or "unknown").strip("_")[:60]


def _parse_date(date_str: str) -> str:
    """'08.08.2024' → '2024-08-08'"""
    if not date_str:
        return ""
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", date_str.strip())
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return date_str.strip()


def _best_file(details: list[dict[str, Any]]) -> dict[str, Any] | None:
    """
    FastAccessDetail listesinden en iyi indirilebilir dosyayı seç.
    IsFileType: 2 = açık download linki, 1 = gömülü/görüntüleme (ama DownloadDocument ile indirilebilir)
    Tercih: IsFileType==2 önce, sonra 1; içerik tipi: PDF > Word > Excel > diğer
    """
    downloadable = [d for d in details if d.get("IsFileType") in (1, 2) and d.get("ContentId")]
    if not downloadable:
        return None
    # IsFileType=2 önce, sonra content type önceliği
    downloadable.sort(key=lambda d: (
        0 if d.get("IsFileType") == 2 else 1,
        CONTENT_TYPE_PRIORITY.get(d.get("ContentType", 99), 99),
    ))
    return downloadable[0]


def item_id(piyasa_key: str, number: str) -> str:
    return f"epdk_{piyasa_key}_{_safe_number(number)}"


def parse_karar(
    raw: dict[str, Any],
    *,
    piyasa_key: str,
    piyasa_label: str,
    fid: str,
    fid_label: str,
) -> dict[str, Any] | None:
    """
    Tek API kaydını normalize eder.
    IsLink==1 → FastAccessDetail ile dosya var
    IsLink==2 → harici URL (v.Url), dosya yok → atla
    IsLink==0 → sadece metin satırı → atla
    """
    is_link = int(raw.get("IsLink") or 0)
    number = str(raw.get("Number") or "").strip()
    title = str(raw.get("Title") or "").strip()
    date_raw = str(raw.get("Date") or "").strip()
    rg_date_raw = str(raw.get("RgDate") or "").strip()
    rg_number = str(raw.get("RgNumber") or "").strip()
    mulga_title = str(raw.get("MulgaTitle") or "").strip()

    karar_date = _parse_date(date_raw)
    rg_date = _parse_date(rg_date_raw)

    doc_id = item_id(piyasa_key, number or title[:40])

    # Tüm indirilebilir dosyaları listele
    details: list[dict[str, Any]] = raw.get("FastAccessDetail") or []
    all_files = [
        {
            "content_id": d.get("ContentId", ""),
            "title": str(d.get("Title") or "").strip(),
            "content_type": d.get("ContentType"),
            "content_type_label": CONTENT_TYPE_LABEL.get(d.get("ContentType"), "?"),
            "is_file_type": d.get("IsFileType"),
            "download_url": f"{DOWNLOAD_URL}?id={quote(str(d.get('ContentId','')), safe='')}",
        }
        for d in details
        if d.get("IsFileType") in (1, 2) and d.get("ContentId")
    ]

    best = _best_file(details)

    result: dict[str, Any] = {
        "item_id": doc_id,
        "doc_id": doc_id,
        "piyasa": piyasa_key,
        "piyasa_label": piyasa_label,
        "fid": fid,
        "fid_label": fid_label,
        "number": number,
        "title": title,
        "mulga": bool(mulga_title),
        "mulga_title": mulga_title,
        "date": karar_date,
        "date_raw": date_raw,
        "rg_date": rg_date,
        "rg_number": rg_number,
        "is_link": is_link,
        "all_files": all_files,
        "pdf_url": f"{DOWNLOAD_URL}?id={quote(str(best['ContentId']), safe='')}" if best else "",
        "pdf_content_id": best.get("ContentId", "") if best else "",
        "pdf_content_type": best.get("ContentType") if best else None,
        "pdf_title": str(best.get("Title") or "") if best else "",
    }

    # IsLink==2 → harici URL kaydı, indirilebilir belge yok
    if is_link == 2:
        result["external_url"] = str(raw.get("Url") or "")
        result["pdf_url"] = ""  # indirme yok

    return result


# ---------------------------------------------------------------------------
# Listeleme
# ---------------------------------------------------------------------------

def collect_piyasa_items(
    piyasa: dict[str, str],
    *,
    piyasa_filter: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """
    Tek piyasa için:
    1. Accordion fId'lerini parse et
    2. Her fId için GetFastAccessList çağır
    → (karar_listesi, fid_listesi)
    """
    if piyasa_filter and piyasa["key"] != piyasa_filter:
        return [], []

    url = BASE_URL + piyasa["url"]
    terminal.info("piyasa basladi", piyasa=piyasa["key"], url=url)

    try:
        html = fetch_html(url)
    except Exception as exc:
        log.error("Piyasa sayfası alınamadı: %s | %s", piyasa["key"], exc)
        return [], []

    accordion_items = parse_accordion_items(html)
    if not accordion_items:
        log.warning("Accordion item bulunamadı: %s", piyasa["key"])
        return [], []

    terminal.info(
        "accordion tarandı",
        piyasa=piyasa["key"],
        fid_sayisi=len(accordion_items),
    )

    all_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for idx, acc in enumerate(accordion_items, 1):
        terminal.progress(
            f"fid_{piyasa['key']}",
            current=idx,
            total=len(accordion_items),
            fid=acc["fId"],
            label=acc["label"][:30],
        )
        time.sleep(PAGE_DELAY)

        try:
            data = post_fast_access(acc["fId"])
        except Exception as exc:
            log.warning("GetFastAccessList başarısız: fId=%s | %s", acc["fId"], exc)
            continue

        if data.get("State") != 1 or not data.get("model"):
            continue

        for raw in data["model"]:
            parsed = parse_karar(
                raw,
                piyasa_key=piyasa["key"],
                piyasa_label=piyasa["label"],
                fid=acc["fId"],
                fid_label=acc["label"],
            )
            if parsed is None:
                continue
            if parsed["doc_id"] in seen_ids:
                # Aynı karar farklı kategorilerde görünebilir
                continue
            seen_ids.add(parsed["doc_id"])
            all_items.append(parsed)

    terminal.info(
        "piyasa bitti",
        piyasa=piyasa["key"],
        bulunan=len(all_items),
    )
    return all_items, accordion_items


# ---------------------------------------------------------------------------
# İndirme
# ---------------------------------------------------------------------------

def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def find_existing_artifact(base_stem: str) -> Path | None:
    candidates = sorted(p for p in OUT_DIR.glob(f"{base_stem}.*") if p.is_file())
    return candidates[0] if candidates else None


def download_doc(
    item: dict[str, Any],
    *,
    artifact_stem: str,
    hash_registry: HashRegistry,
) -> dict[str, Any]:
    if not item["pdf_url"]:
        raise ValueError("İndirme URL'si yok (IsLink==2 veya dosya yok)")
    session = get_session()
    time.sleep(DOC_DELAY)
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
        temp_path, item["doc_id"], "epdk", path_hint=str(final_path),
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
    safe_num = _safe_number(item["number"] or item["title"][:30])
    artifact_stem = f"epdk_{item['piyasa']}_{safe_num}"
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
        payload = {**item, "saved_path": str(existing), "saved_at": datetime.now().isoformat(),
                   "artifact_status": "existing", "saved_extension": existing.suffix}
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    # İndirilebilir dosyası olmayan kararlar (IsLink==2 / harici URL)
    if not item["pdf_url"]:
        payload = {**item, "saved_at": datetime.now().isoformat(), "artifact_status": "no_file"}
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "no_file", "had_artifact": False, "item": item, "bytes_written": 0}

    if dry_run:
        payload = {**item, "saved_path": str(OUT_DIR / f"{artifact_stem}.pdf"),
                   "saved_at": datetime.now().isoformat(), "dry_run": True}
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    try:
        dl = download_doc(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    except Exception as exc:
        log.error("Belge indirilemedi: %s | %s", doc_id, exc)
        write_error_event({
            "source": "epdk", "code": "download_failed",
            "doc_id": doc_id, "pdf_url": item.get("pdf_url", ""),
            "message": str(exc),
        })
        return {"status": "error", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_status = dl["status"]
    payload = {**item, "saved_path": dl.get("saved_path", ""), "saved_at": datetime.now().isoformat(),
               "artifact_status": artifact_status, "saved_extension": dl.get("saved_extension", "")}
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

def build_coverage(
    *,
    piyasa_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_piyasalar: set[str],
) -> list[CoverageEntry]:
    result_by_id = {r["item"]["doc_id"]: r for r in results if r.get("item")}
    entries: list[CoverageEntry] = []

    for piyasa in PIYASALAR:
        key = piyasa["key"]
        items = piyasa_to_items.get(key, [])
        page_results = [result_by_id[i["doc_id"]] for i in items if i["doc_id"] in result_by_id]
        entries.append(CoverageEntry(
            source_key=f"epdk:{key}",
            source_label=f"EPDK {piyasa['label']}",
            expected_count=len(items),
            parsed_count=len(items),
            ok=sum(1 for r in page_results if r["status"] == "downloaded"),
            skip=sum(1 for r in page_results if r["status"] in {"skip", "dry_run", "no_file"}),
            duplicate=sum(1 for r in page_results if r["status"] == "duplicate"),
            fail=sum(1 for r in page_results if r["status"] == "error"),
            has_failures=key in failed_piyasalar or any(r["status"] == "error" for r in page_results),
            extra={"piyasa": key, "karar_count": len(items)},
        ))

    return entries


# ---------------------------------------------------------------------------
# Argparse + main
# ---------------------------------------------------------------------------

def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.piyasa])


def parse_args() -> argparse.Namespace:
    piyasa_keys = [p["key"] for p in PIYASALAR]
    parser = argparse.ArgumentParser(description="EPDK kurul kararları indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kararı işle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry'yi sıfırla")
    parser.add_argument(
        "--piyasa", default="",
        choices=[""] + piyasa_keys,
        help=f"Sadece belirtilen piyasayı işle: {piyasa_keys}",
    )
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
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="piyasalar")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="epdk",
        unit_key="epdk",
        unit_label="EPDK Kurul Kararları",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    terminal.info(
        "listeleme basladi",
        piyasa=args.piyasa or "tumu",
        workers=args.workers,
        dry_run=args.dry_run,
        limit=args.limit or None,
    )

    # --- Listeleme ---
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    piyasa_to_items: dict[str, list[dict[str, Any]]] = {}
    failed_piyasalar: set[str] = set()

    for piyasa in PIYASALAR:
        if args.piyasa and piyasa["key"] != args.piyasa:
            continue
        try:
            items, _ = collect_piyasa_items(piyasa, piyasa_filter=args.piyasa)
        except Exception as exc:
            log.error("Piyasa listeleme başarısız: %s | %s", piyasa["key"], exc)
            write_error_event({"source": "epdk", "code": "piyasa_failed",
                               "piyasa": piyasa["key"], "message": str(exc)})
            failed_piyasalar.add(piyasa["key"])
            continue

        piyasa_to_items[piyasa["key"]] = items
        for item in items:
            if item["doc_id"] not in discovered_ids:
                discovered.append(item)
                discovered_ids.add(item["doc_id"])

        if args.limit and len(discovered) >= args.limit:
            break

    if args.limit:
        discovered = discovered[: args.limit]

    terminal.info(
        "listeleme tamamlandi",
        bulunan=len(discovered),
        piyasa_sayisi=len(piyasa_to_items),
        basarisiz=len(failed_piyasalar),
    )

    # --- Belge indirme ---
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
                    "source": "epdk", "code": "item_process_failed",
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
                        "source": "epdk", "code": "item_process_failed",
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
    for entry in build_coverage(
        piyasa_to_items=piyasa_to_items,
        results=results,
        failed_piyasalar=failed_piyasalar,
    ):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for r in results if r["status"] == "downloaded")
    skipped = sum(1 for r in results if r["status"] in {"skip", "no_file"})
    duplicates = sum(1 for r in results if r["status"] == "duplicate")
    failed = sum(1 for r in results if r["status"] == "error")
    dry_run_count = sum(1 for r in results if r["status"] == "dry_run")
    no_file_count = sum(1 for r in results if r["status"] == "no_file")
    bytes_written = sum(int(r.get("bytes_written", 0)) for r in results)

    # --- Manifest ---
    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"],
            "piyasa": item["piyasa"],
            "piyasa_label": item["piyasa_label"],
            "number": item["number"],
            "date": item["date"],
            "rg_date": item["rg_date"],
            "rg_number": item["rg_number"],
            "fid_label": item["fid_label"],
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
                entry["doc_id"], source="epdk", unit_key="epdk",
                unit_label="EPDK Kurul Kararları", title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"], source="epdk", unit_key="epdk",
                unit_label="EPDK Kurul Kararları", title=entry.get("title", ""),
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
            source="epdk",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{
                "unit_key": "epdk",
                "unit_label": "EPDK Kurul Kararları",
                "document_count": len(manifest_entries),
                "documents": manifest_entries,
            }],
            generated_at=run_finished_at.isoformat(),
        ),
    )

    status = "partial" if (failed or failed_piyasalar) else "success"
    write_run_summary(
        OUT_DIR,
        {
            "source": "epdk",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": status,
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "piyasa": args.piyasa or None,
            },
            "scope": {
                "unit_type": "piyasa",
                "units_total": len(piyasa_to_items) + len(failed_piyasalar),
                "units_processed": len(piyasa_to_items),
                "units_failed": len(failed_piyasalar),
            },
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "no_file": no_file_count,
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
        "EPDK tamamlandi | karar=%s ok=%s skip=%s dup=%s no_file=%s fail=%s dry=%s bytes=%s",
        len(discovered), downloaded_ok, skipped, duplicates, no_file_count, failed, dry_run_count, bytes_written,
    )
    terminal.summary(
        "calistirma tamamlandi",
        karar=len(discovered),
        ok=downloaded_ok,
        skip=skipped,
        duplicate=duplicates,
        no_file=no_file_count,
        fail=failed,
        dry_run=dry_run_count,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
