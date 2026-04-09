#!/usr/bin/env python3
"""SPK Haftalık Bülten İndirici

Sermaye Piyasası Kurulu haftalık bültenlerini (PDF) indirir.

Kaynak: https://www.spk.gov.tr/spk-bultenleri
Kapsam: 2005–günümüz (yıl bazlı sayfa yapısı, pagination desteği)

URL şeması:
  Mevcut 2 yıl : /spk-bultenleri/{YYYY}-yili-spk-bultenleri
  Geçmiş yıllar: /spk-bultenleri/gecmis-yillara-ait-bultenler/{YYYY}-yili-spk-bultenleri
  PDF           : https://spk.gov.tr/data/{hash}/{YYYY}-{NN}.pdf

Not: SPK'nın SSL sertifikası yerel CA zincirinde doğrulanamıyor;
     urllib3.disable_warnings + session.verify=False ile aşılır.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib3
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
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

# SPK SSL sertifikası yerel CA zincirinde doğrulanamıyor — uyarıyı kapat
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

BASE_URL = "https://www.spk.gov.tr"
PAST_YEARS_INDEX_URL = BASE_URL + "/spk-bultenleri/gecmis-yillara-ait-bultenler"

OUT_DIR = Path("data/raw/spk_bultenleri")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_spk.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_spk.json")
COVERAGE_REPORT_FILE = Path("data/registry/spk_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/spk_manifest_state.json")
LOG_FILE = Path("logs/scrapers/spk_bultenleri.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("SPK_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("SPK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("SPK_PAGE_DELAY", "0.3"))
PDF_DELAY = float(os.getenv("SPK_PDF_DELAY", "0.15"))

TR_MONTHS: dict[str, str] = {
    "ocak": "01",
    "şubat": "02", "subat": "02",
    "mart": "03",
    "nisan": "04",
    "mayıs": "05", "mayis": "05",
    "haziran": "06",
    "temmuz": "07",
    "ağustos": "08", "agustos": "08",
    "eylül": "09", "eylul": "09",
    "ekim": "10",
    "kasım": "11", "kasim": "11",
    "aralık": "12", "aralik": "12",
}

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("spk", throttle_seconds=0.4)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _build_spk_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.verify = False
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9",
    })
    return session


def get_session() -> requests.Session:
    return get_thread_session("spk_bultenleri", builder=_build_spk_session)


def fetch_html(url: str) -> str:
    session = get_session()
    resp = request_with_retry(
        session, "GET", url,
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=0.75,
        verify=False,
    )
    resp.raise_for_status()
    return resp.text


# ---------------------------------------------------------------------------
# Yardımcı fonksiyonlar
# ---------------------------------------------------------------------------

def slugify(value: str) -> str:
    v = value.lower().strip()
    v = v.replace("ı", "i").replace("ğ", "g").replace("ü", "u")
    v = v.replace("ş", "s").replace("ö", "o").replace("ç", "c")
    v = re.sub(r"[^a-z0-9]+", "_", v)
    return v.strip("_")[:80] or "bulten"


def parse_bulten_no(text: str) -> tuple[str, str]:
    """
    'Bülten No : 2024/60'  → ('2024', '60')
    '2024-54'              → ('2024', '54')
    PDF dosya adı '2024-60.pdf' → ('2024', '60')
    """
    m = re.search(r"(\d{4})[/\-](\d+)", text)
    if m:
        return m.group(1), m.group(2).lstrip("0") or "0"
    return "", ""


def parse_yayin_tarihi(text: str) -> str:
    """'Yayımlanma : 31 Aralık 2024 Salı' → '2024-12-31'"""
    text = text.lower()
    m = re.search(r"(\d{1,2})\s+([a-züşçöğı]+)\s+(\d{4})", text)
    if not m:
        return ""
    day, month_tr, year = m.groups()
    month = TR_MONTHS.get(month_tr, "")
    if not month:
        return ""
    return f"{year}-{month}-{int(day):02d}"


def bulten_item_id(year: str, no: str) -> str:
    """Benzersiz, sıralanabilir ID: spk_2024_060"""
    return f"spk_{year}_{no.zfill(3)}"


# ---------------------------------------------------------------------------
# HTML Parsing
# ---------------------------------------------------------------------------

_RE_PDF_PATH = re.compile(r"/data/[a-f0-9]+/(\d{4})-(\d+)\.pdf$", re.I)


def parse_year_page(html: str, *, year_slug: str) -> list[dict[str, Any]]:
    """Bir yıl sayfasındaki tüm bülten linklerini parse eder."""
    soup = BeautifulSoup(html, "html.parser")
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for a in soup.select("a[href]"):
        href = a.get("href", "")
        m = _RE_PDF_PATH.search(href)
        if not m:
            continue

        fn_year, fn_no = m.group(1), m.group(2).lstrip("0") or "0"
        text = a.get_text(" ", strip=True)

        # Bülten no: önce link metninden, yoksa dosya adından
        year_str, no_str = parse_bulten_no(text)
        if not year_str:
            year_str, no_str = fn_year, fn_no

        item_id = bulten_item_id(year_str, no_str)
        if item_id in seen_ids:
            continue
        seen_ids.add(item_id)

        yayin_tarihi = parse_yayin_tarihi(text)
        bulten_no = f"{year_str}/{no_str}"
        bulten_no_norm = f"{year_str}-{no_str.zfill(3)}"
        pdf_url = href if href.startswith("http") else BASE_URL + href

        items.append({
            "item_id": item_id,
            "doc_id": item_id,
            "year": year_str,
            "bulten_no": bulten_no,
            "bulten_no_norm": bulten_no_norm,
            "yayin_tarihi": yayin_tarihi,
            "pdf_url": pdf_url,
            "title": f"SPK Bülteni {bulten_no}" + (f" ({yayin_tarihi})" if yayin_tarihi else ""),
            "year_slug": year_slug,
            "source_url": BASE_URL + f"/spk-bultenleri/{year_slug}",
        })

    return items


def _has_next_page(html: str) -> bool:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.select("a[href*='?s=']"):
        label = a.get_text(strip=True)
        if label in (">", ">>"):
            return True
    return False


def _page_url(base_url: str, page: int) -> str:
    return base_url if page == 1 else f"{base_url}?s={page}"


# ---------------------------------------------------------------------------
# Yıl keşfi
# ---------------------------------------------------------------------------

def collect_year_slugs(*, year_filter: str = "") -> list[str]:
    """
    Mevcut ve geçmiş yıllara ait tüm slug'ları toplar.
    Sıralama: yeniden eskiye.
    """
    slugs: list[str] = []
    seen: set[str] = set()

    # Mevcut iki yıl doğrudan biliniyor
    current_year = datetime.now().year
    for yr in range(current_year, current_year - 2, -1):
        slug = f"{yr}-yili-spk-bultenleri"
        if slug not in seen:
            slugs.append(slug)
            seen.add(slug)

    # Geçmiş yıllar: sayfalanmış index
    page = 1
    while True:
        url = _page_url(PAST_YEARS_INDEX_URL, page)
        try:
            html = fetch_html(url)
        except Exception as exc:
            log.warning("Geçmiş yıllar sayfası alınamadı (s=%s): %s", page, exc)
            break

        soup = BeautifulSoup(html, "html.parser")
        found_new = False
        for a in soup.select("a[href]"):
            href = a.get("href", "")
            m = re.search(r"gecmis-yillara-ait-bultenler/(\d{4}-yili-spk-bultenleri)", href)
            if m:
                slug = m.group(1)
                if slug not in seen:
                    slugs.append(slug)
                    seen.add(slug)
                    found_new = True

        if not _has_next_page(html):
            break
        page += 1
        time.sleep(PAGE_DELAY)

    if year_filter:
        slugs = [s for s in slugs if s.startswith(year_filter)]

    return slugs


def fetch_year_items(year_slug: str) -> list[dict[str, Any]]:
    """Bir yılın tüm bülten item'larını sayfa sayfa toplar."""
    try:
        yr = int(year_slug[:4])
    except ValueError:
        yr = 0

    current_year = datetime.now().year
    if yr >= current_year - 1:
        base_url = f"{BASE_URL}/spk-bultenleri/{year_slug}"
    else:
        base_url = f"{BASE_URL}/spk-bultenleri/gecmis-yillara-ait-bultenler/{year_slug}"

    all_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    page = 1

    while True:
        url = _page_url(base_url, page)
        try:
            html = fetch_html(url)
        except Exception as exc:
            log.warning("Yıl sayfası alınamadı: %s (s=%s): %s", year_slug, page, exc)
            break

        page_items = parse_year_page(html, year_slug=year_slug)
        for item in page_items:
            if item["item_id"] not in seen_ids:
                all_items.append(item)
                seen_ids.add(item["item_id"])

        if not _has_next_page(html) or not page_items:
            break
        page += 1
        time.sleep(PAGE_DELAY)

    return all_items


# ---------------------------------------------------------------------------
# Artifact indirme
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
    session = get_session()
    time.sleep(PDF_DELAY)

    resp = request_with_retry(
        session,
        "GET",
        item["pdf_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        stream=True,
        verify=False,
    )
    resp.raise_for_status()

    content = resp.content
    ext = detect_download_extension(content, resp.headers.get("content-type", ""), item["pdf_url"]) or ".pdf"
    final_path = OUT_DIR / f"{artifact_stem}{ext}"
    temp_path = final_path.with_suffix(ext + ".download")

    atomic_write_bytes(temp_path, content)

    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "spk",
        path_hint=str(final_path),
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


# ---------------------------------------------------------------------------
# Item işleme
# ---------------------------------------------------------------------------

def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"spk_{item['bulten_no_norm']}__{doc_id}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    existing = find_existing_artifact(artifact_stem)

    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    prev_status = str(meta.get("artifact_status") or ("dry_run" if meta.get("dry_run") else ""))

    # Checkpoint + meta dosyası varsa atla
    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing or prev_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing is not None, "item": item, "bytes_written": 0}

    # Dosya var, değişmemiş → meta güncelle, atla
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

    # Dry-run → sadece meta yaz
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

    # İndir
    try:
        dl = download_pdf(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    except Exception as exc:
        log.error("PDF indirilemedi: %s | %s", doc_id, exc)
        write_error_event({"source": "spk", "code": "download_failed", "doc_id": doc_id,
                           "pdf_url": item.get("pdf_url", ""), "message": str(exc)})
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

def build_year_coverage(
    *,
    year_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_years: set[str],
) -> list[CoverageEntry]:
    result_by_id = {r["item"]["doc_id"]: r for r in results if r.get("item")}
    entries: list[CoverageEntry] = []

    for year_slug in sorted(year_to_items, reverse=True):
        items = year_to_items[year_slug]
        page_results = [result_by_id[i["doc_id"]] for i in items if i["doc_id"] in result_by_id]
        entries.append(CoverageEntry(
            source_key=f"spk:{year_slug}",
            source_label=f"SPK {year_slug[:4]}",
            expected_count=len(items),
            parsed_count=len(items),
            ok=sum(1 for r in page_results if r["status"] == "downloaded"),
            skip=sum(1 for r in page_results if r["status"] in {"skip", "dry_run"}),
            duplicate=sum(1 for r in page_results if r["status"] == "duplicate"),
            fail=sum(1 for r in page_results if r["status"] == "error"),
            has_failures=year_slug in failed_years or any(r["status"] == "error" for r in page_results),
            extra={"year": year_slug[:4], "bulten_count": len(items)},
        ))

    for year_slug in sorted(failed_years - set(year_to_items)):
        entries.append(CoverageEntry(
            source_key=f"spk:{year_slug}",
            source_label=f"SPK {year_slug[:4]}",
            expected_count=0,
            parsed_count=0,
            fail=1,
            has_failures=True,
        ))

    return entries


# ---------------------------------------------------------------------------
# Argparse + main
# ---------------------------------------------------------------------------

def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.year])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="SPK haftalık bülten indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N bülteni işle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry'yi sıfırla")
    parser.add_argument("--year", default="", help="Sadece belirtilen yılı işle (örn: 2024)")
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
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="years")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="spk",
        unit_key="spk",
        unit_label="SPK Bültenleri",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    # --- Yıl keşfi ---
    terminal.info("yil listesi aliniyor")
    try:
        year_slugs = collect_year_slugs(year_filter=args.year)
    except Exception as exc:
        log.error("Yıl listesi alınamadı: %s", exc)
        write_error_event({"source": "spk", "code": "year_list_failed", "message": str(exc)})
        return

    terminal.info(
        "listeleme basladi",
        yil_sayisi=len(year_slugs),
        workers=args.workers,
        dry_run=args.dry_run,
        limit=args.limit or None,
    )

    # --- Yıl bazlı bülten listesi ---
    year_to_items: dict[str, list[dict[str, Any]]] = {}
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_years: set[str] = set()

    for idx, year_slug in enumerate(year_slugs, 1):
        terminal.progress(
            "yillar",
            current=idx,
            total=len(year_slugs),
            yil=year_slug[:4],
            bulunan=len(discovered),
        )
        time.sleep(PAGE_DELAY)
        try:
            items = fetch_year_items(year_slug)
        except Exception as exc:
            log.warning("Yıl items alınamadı: %s | %s", year_slug, exc)
            write_error_event({"source": "spk", "code": "year_items_failed",
                               "year": year_slug, "message": str(exc)})
            failed_years.add(year_slug)
            continue

        year_to_items[year_slug] = items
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
        yil_sayisi=len(year_to_items),
        basarisiz_yil=len(failed_years),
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
                write_error_event({"source": "spk", "code": "item_process_failed",
                                   "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress(
                "bultenler",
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
                    write_error_event({"source": "spk", "code": "item_process_failed",
                                       "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress(
                    "bultenler",
                    current=completed,
                    total=len(discovered),
                    force=completed == len(discovered),
                )

    # --- Coverage ---
    for entry in build_year_coverage(
        year_to_items=year_to_items,
        results=results,
        failed_years=failed_years,
    ):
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
            "year": item["year"],
            "bulten_no": item["bulten_no"],
            "yayin_tarihi": item["yayin_tarihi"],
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
                entry["doc_id"], source="spk", unit_key="spk",
                unit_label="SPK Bültenleri", title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"], source="spk", unit_key="spk",
                unit_label="SPK Bültenleri", title=entry.get("title", ""),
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
            source="spk",
            manifest_scope="global",
            unit_type="bulletin",
            manifests=[{
                "unit_key": "spk",
                "unit_label": "SPK Bültenleri",
                "document_count": len(manifest_entries),
                "documents": manifest_entries,
            }],
            generated_at=run_finished_at.isoformat(),
        ),
    )

    status = "partial" if (failed or failed_years) else "success"
    write_run_summary(
        OUT_DIR,
        {
            "source": "spk",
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
                "units_total": len(year_to_items) + len(failed_years),
                "units_processed": len(year_to_items),
                "units_failed": len(failed_years),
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
        "SPK tamamlandi | bulten=%s ok=%s skip=%s dup=%s fail=%s dry=%s bytes=%s",
        len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count, bytes_written,
    )
    terminal.summary(
        "calistirma tamamlandi",
        bulten=len(discovered),
        ok=downloaded_ok,
        skip=skipped,
        duplicate=duplicates,
        fail=failed,
        dry_run=dry_run_count,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
