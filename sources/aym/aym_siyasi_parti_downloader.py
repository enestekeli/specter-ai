#!/usr/bin/env python3
from __future__ import annotations
"""
AYM Siyasi Parti Kararlari indirici.

Kaynak:
  https://siyasipartikararlar.anayasa.gov.tr

Cikti:
  data/raw/aym_siyasi_parti_kararlari/
    meta_{year}_{no}_{kind}.json
    {year}-{no}-{kind}.pdf
"""

import argparse
import hashlib
import json
import logging
import math
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests
from bs4 import BeautifulSoup
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    Checkpoint as CoreCheckpoint,
    HashRegistry as CoreHashRegistry,
    TerminalReporter,
    atomic_write_json,
    build_manifest_index,
    detect_download_extension,
    ensure_jsonl_artifact,
    metadata_json_path,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)
from sources.aym.aym_common import (
    build_aym_session,
    build_pdf_urls as common_build_pdf_urls,
    extract_pdf_url_from_detail as common_extract_pdf_url_from_detail,
    get_aym_thread_session,
    request_with_retry as common_request_with_retry,
    tr_date_to_iso as common_tr_date_to_iso,
)


BASE_URL = "https://siyasipartikararlar.anayasa.gov.tr"
LIST_URL = BASE_URL + "/?page={page}"
DETAIL_URL = BASE_URL + "/SP/{year}/{no}/{kind}"
PDF_URL_PATTERNS = [
    BASE_URL + "/Dosyalar/Kararlar/KararPDF/{year}-{no}-spk.pdf",
    BASE_URL + "/Dosyalar/Kararlar/KararPDF/K.{year}-{no}.pdf",
]

OUT_DIR = Path("data/raw/aym_siyasi_parti_kararlari")
METADATA_DIR = OUT_DIR / "metadata"
CHECKPOINT_FILE = Path("data/registry/.checkpoint_aym_siyasi_parti.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_aym_siyasi_parti.json")
LOG_FILE = Path("logs/scrapers/aym_siyasi_parti_kararlari.log")
MISSING_REPORT_FILE = Path("logs/scrapers/missing_kararlar_siyasi_parti.json")

DEFAULT_PAGE_SIZE = 10
MAX_WORKERS = int(os.getenv("AYM_SP_MAX_WORKERS", os.getenv("AYM_MAX_WORKERS", "10")))
LIST_REQ_DELAY = float(os.getenv("AYM_SP_LIST_REQ_DELAY", "0.8"))
DETAIL_REQ_DELAY = float(os.getenv("AYM_SP_DETAIL_REQ_DELAY", "0.8"))
PDF_REQ_DELAY = float(os.getenv("AYM_SP_PDF_REQ_DELAY", "0.8"))
RETRY_DELAY = float(os.getenv("AYM_SP_RETRY_DELAY", os.getenv("AYM_RETRY_DELAY", "5.0")))
MAX_RETRIES = int(os.getenv("AYM_SP_MAX_RETRIES", os.getenv("AYM_MAX_RETRIES", "3")))
CHECKPOINT_SAVE_EVERY = int(os.getenv("AYM_SP_CHECKPOINT_SAVE_EVERY", "25"))
HASH_SAVE_EVERY = int(os.getenv("AYM_SP_HASH_SAVE_EVERY", "25"))
JITTER_RATIO = float(os.getenv("AYM_SP_JITTER_RATIO", os.getenv("AYM_JITTER_RATIO", "0.25")))
LOG_MAX_BYTES = int(os.getenv("AYM_SP_LOG_MAX_BYTES", str(5 * 1024 * 1024)))
LOG_BACKUP_COUNT = int(os.getenv("AYM_SP_LOG_BACKUP_COUNT", "5"))

_thread_local = threading.local()


log = setup_logger(
    __name__,
    log_file=LOG_FILE,
    level=logging.INFO,
    max_bytes=LOG_MAX_BYTES,
    backup_count=LOG_BACKUP_COUNT,
)
terminal = TerminalReporter("aym_siyasi_parti", throttle_seconds=0.4)


def make_session() -> requests.Session:
    return build_aym_session(base_url=BASE_URL)


def get_thread_session() -> requests.Session:
    return get_aym_thread_session("aym_siyasi_parti_downloader", make_session)


def build_pdf_urls(year: str, no: str) -> list[str]:
    return common_build_pdf_urls(year, no, PDF_URL_PATTERNS)


def extract_pdf_url_from_detail(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if "KararPDF" not in href:
            continue
        if href.startswith("/"):
            return BASE_URL + href
        if href.startswith("http"):
            return href
    return common_extract_pdf_url_from_detail(html, base_url=BASE_URL)


def get_with_retry(session: requests.Session, url: str, **kwargs) -> requests.Response:
    return request_with_retry(session, "GET", url, acceptable_statuses={200}, **kwargs)


def tr_date_to_iso(date_str: str) -> str:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", date_str.strip())
    if m:
        return f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
    return date_str.strip()


def parse_list_page(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    kararlar = []
    seen = set()

    for a in soup.find_all("a", href=re.compile(r"/SP/\d+/\d+/\d+")):
        href = a.get("href", "")
        m = re.search(r"/SP/(\d+)/(\d+)/(\d+)", href)
        if not m:
            continue
        year, no, kind = m.group(1), m.group(2), m.group(3)
        karar_id = f"{year}_{no}_{kind}"
        if karar_id in seen:
            continue
        seen.add(karar_id)

        text = a.get_text(" ", strip=True)
        esas_m = re.search(r"E\.(\d{4}/\d+)", text)
        karar_m = re.search(r"K\.(\d{4}/\d+)", text)

        kararlar.append(
            {
                "year": year,
                "no": no,
                "kind": kind,
                "karar_id": karar_id,
                "esas_no": esas_m.group(1) if esas_m else "",
                "karar_no": karar_m.group(1) if karar_m else "",
                "url": BASE_URL + href if href.startswith("/") else href,
                "ozet": text[:300],
            }
        )

    return kararlar


def extract_total_results(html: str) -> int | None:
    m = re.search(r"(\d[\d.]*)\s+Karar\s+Bulundu", html, flags=re.IGNORECASE)
    if not m:
        return None
    return int(m.group(1).replace(".", ""))


def get_total_pages(session: requests.Session) -> tuple[int, int, int]:
    r = get_with_retry(session, LIST_URL.format(page=1))
    soup = BeautifulSoup(r.text, "html.parser")
    count_text = soup.get_text(" ", strip=True)
    first_page_count = len(parse_list_page(r.text)) or DEFAULT_PAGE_SIZE

    pagination_last = 1
    for a in soup.find_all("a", href=re.compile(r"[?&]page=\d+")):
        m = re.search(r"page=(\d+)", a.get("href", ""))
        if m:
            pagination_last = max(pagination_last, int(m.group(1)))

    total = extract_total_results(count_text)
    if total is not None:
        computed_last = max(1, math.ceil(total / first_page_count))
        last_page = max(pagination_last, computed_last)
    else:
        total = pagination_last * first_page_count
        last_page = pagination_last

    log.info(
        f"Toplam {total} karar, {last_page} sayfa "
        f"({first_page_count}/sayfa, pagination son link={pagination_last})"
    )
    return total, last_page, first_page_count


def fetch_list_page(session: requests.Session, page: int, total_pages: int) -> list[dict]:
    r = get_with_retry(session, LIST_URL.format(page=page))
    kararlar = parse_list_page(r.text)
    if not kararlar and page < total_pages:
        raise ValueError(f"Sayfa {page} bos parse edildi")
    return kararlar


META_FIELD_MAP = {
    "Karar No": "karar_no",
    "Esas No": "esas_no",
    "Karar Tarihi": "karar_tarihi",
    "Künye": "kunye",
    "Karar Türü (Dosya Sonucu)": "karar_sonucu",
    "Karar Türü": "karar_turu",
    "Davacı - Davalı": "davaci_davali",
    "Resmi Gazete": "rg_raw",
}


def parse_detail_page(html: str, year: str, no: str, kind: str) -> dict:
    soup = BeautifulSoup(html, "html.parser")
    meta = {
        "year": year,
        "no": no,
        "kind": kind,
        "karar_id": f"{year}_{no}_{kind}",
        "kategori": "aym_siyasi_parti",
        "pdf_url": extract_pdf_url_from_detail(html) or build_pdf_urls(year, no)[0],
    }

    tables = soup.find_all("table")
    heyet = []
    meta_table = None

    for table in tables:
        rows = table.find_all("tr")
        if not rows:
            continue
        sample = [[c.get_text(" ", strip=True) for c in row.find_all(["td", "th"])] for row in rows[:8]]
        if any(cells and cells[0] in META_FIELD_MAP for cells in sample):
            meta_table = table
            break
        for cells in sample:
            for cell in cells:
                if cell.startswith(("Başkan", "Başkanvekili", "Üye")):
                    heyet.extend(x for x in cells if x)

    if meta_table:
        for row in meta_table.find_all("tr"):
            cells = row.find_all(["td", "th"])
            if len(cells) < 2:
                continue
            key = cells[0].get_text(" ", strip=True)
            val = cells[1].get_text(" ", strip=True)
            field = META_FIELD_MAP.get(key)
            if field:
                meta[field] = val

    if heyet:
        meta["heyet"] = heyet

    rg_raw = meta.pop("rg_raw", "")
    rg_m = re.match(r"(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(\d+)", rg_raw)
    if rg_m:
        meta["rg_tarihi"] = tr_date_to_iso(rg_m.group(1))
        meta["rg_sayisi"] = rg_m.group(2)
    else:
        meta["rg_tarihi"] = ""
        meta["rg_sayisi"] = ""

    if meta.get("karar_tarihi"):
        meta["karar_tarihi"] = tr_date_to_iso(meta["karar_tarihi"])

    return meta


def download_pdf(
    session: requests.Session,
    year: str,
    no: str,
    out_path: Path,
    hash_registry: HashRegistry,
    karar_id: str,
    extra_urls: list[str] | None = None,
) -> str:
    last_error = None
    urls = []
    for url in (extra_urls or []) + build_pdf_urls(year, no):
        if url and url not in urls:
            urls.append(url)

    for url in urls:
        r = None
        try:
            r = request_with_retry(
                session,
                "GET",
                url,
                acceptable_statuses={200, 404},
                timeout=60,
                stream=True,
            )
            ext = detect_download_extension(b"", r.headers.get("Content-Type", ""), url)
            if r.status_code == 200 and ext in {".pdf", ".doc", ".docx", ".json"}:
                final_path = out_path.with_suffix(ext)
                etag = r.headers.get("ETag", "")
                last_modified = r.headers.get("Last-Modified", "")
                with open(final_path, "wb") as f:
                    for chunk in r.iter_content(65536):
                        f.write(chunk)
                orig = hash_registry.check_and_register(
                    final_path,
                    karar_id,
                    etag=etag,
                    last_modified=last_modified,
                )
                if orig:
                    final_path.unlink()
                    return f"duplicate:{orig}"
                return "ok"
            last_error = f"status={r.status_code}"
        except Exception as e:
            last_error = str(e)
        finally:
            if r is not None:
                r.close()

    log.warning(f"PDF yok/indirilemedi: {karar_id} - {last_error}")
    return "not_found" if (last_error or "").startswith("status=404") else "error"


def register_existing_pdf(pdf_path: Path, karar_id: str, hash_registry: HashRegistry) -> str:
    orig = hash_registry.check_and_register(pdf_path, karar_id)
    if orig:
        return f"duplicate:{orig}"
    return "exists"


def find_existing_document(base_stem: str) -> Path | None:
    candidates = sorted(path for path in OUT_DIR.glob(f"{base_stem}.*") if path.is_file())
    return candidates[0] if candidates else None


def check_remote_pdf_change(
    session: requests.Session,
    year: str,
    no: str,
    karar_id: str,
    hash_registry: HashRegistry,
    extra_urls: list[str] | None = None,
) -> str:
    remote_meta = hash_registry.get_remote_meta(karar_id)
    headers = {}
    if remote_meta.get("etag"):
        headers["If-None-Match"] = remote_meta["etag"]
    if remote_meta.get("last_modified"):
        headers["If-Modified-Since"] = remote_meta["last_modified"]

    urls = []
    for url in (extra_urls or []) + build_pdf_urls(year, no):
        if url and url not in urls:
            urls.append(url)

    for url in urls:
        r = None
        try:
            r = request_with_retry(
                session,
                "GET",
                url,
                acceptable_statuses={200, 304, 404},
                timeout=30,
                stream=True,
                headers=headers,
            )
            if r.status_code == 304:
                return "not_modified"
            if r.status_code == 404:
                continue
            ext = detect_download_extension(b"", r.headers.get("Content-Type", ""), url)
            if r.status_code == 200 and ext in {".pdf", ".doc", ".docx", ".json"}:
                etag = r.headers.get("ETag", "")
                last_modified = r.headers.get("Last-Modified", "")
                hash_registry.update_remote_meta(
                    karar_id,
                    etag=etag,
                    last_modified=last_modified,
                )
                if (
                    (remote_meta.get("etag") and remote_meta.get("etag") == etag)
                    or (remote_meta.get("last_modified") and remote_meta.get("last_modified") == last_modified)
                ):
                    return "not_modified"
                return "changed"
        except Exception as e:
            log.warning(f"Remote PDF kontrol hatası: {karar_id} | {e}")
            return "unknown"
        finally:
            if r is not None:
                r.close()
    return "not_found"


def isle_karar(session: requests.Session | None, karar: dict, checkpoint: Checkpoint, hash_registry: HashRegistry) -> str:
    session = session or get_thread_session()
    year = karar["year"]
    no = karar["no"]
    kind = karar["kind"]
    karar_id = karar["karar_id"]

    if checkpoint.is_karar_done(karar_id):
        return "skip"

    meta_path = metadata_json_path(OUT_DIR, f"{year}_{no}_{kind}")
    pdf_path = find_existing_document(f"{year}-{no}-{kind}") or (OUT_DIR / f"{year}-{no}-{kind}.pdf")

    try:
        if not meta_path.exists():
            detail_url = DETAIL_URL.format(year=year, no=no, kind=kind)
            r = get_with_retry(session, detail_url)
            meta = parse_detail_page(r.text, year, no, kind)
            if karar.get("ozet"):
                meta.setdefault("ozet", karar["ozet"])
            atomic_write_json(meta_path, meta)
        else:
            meta = json.loads(meta_path.read_text("utf-8"))

        pdf_candidates = [meta.get("pdf_url", "")]
        pdf_status = "exists"
        if not pdf_path.exists():
            pdf_status = download_pdf(session, year, no, pdf_path, hash_registry, karar_id, extra_urls=pdf_candidates)
            pdf_path = find_existing_document(f"{year}-{no}-{kind}") or pdf_path
        elif karar_id not in hash_registry.id_index:
            pdf_status = register_existing_pdf(pdf_path, karar_id, hash_registry)
        else:
            remote_status = check_remote_pdf_change(session, year, no, karar_id, hash_registry, extra_urls=pdf_candidates)
            if remote_status == "changed" or hash_registry.has_changed(pdf_path, karar_id):
                log.info(f"PDF değişikliği tespit edildi, yeniden indiriliyor: {karar_id}")
                pdf_path.unlink()
                pdf_status = download_pdf(session, year, no, pdf_path, hash_registry, karar_id, extra_urls=pdf_candidates)
                pdf_path = find_existing_document(f"{year}-{no}-{kind}") or pdf_path
            elif remote_status == "not_found":
                pdf_status = "not_found"

        had_pdf = pdf_status in ("ok", "exists")
        if pdf_status.startswith("duplicate:"):
            meta["duplicate_of"] = pdf_status.split(":", 1)[1]
            meta["saved_extension"] = pdf_path.suffix.lower() if pdf_path.exists() else ""
            atomic_write_json(meta_path, meta)
            checkpoint.mark_karar(karar_id, False)
            return "duplicate"

        if pdf_path.exists():
            meta["saved_extension"] = pdf_path.suffix.lower()
            atomic_write_json(meta_path, meta)
        checkpoint.mark_karar(karar_id, had_pdf)
        log.info(f"OK {karar_id}")
        return "ok"
    except Exception as e:
        log.error(f"Hata: {karar_id} - {e}")
        return "error"


def _validate_coverage(
    discovered_ids: set[str],
    page_to_ids: dict[int, list[str]],
    page_counts: dict[int, int],
    total_records: int,
    total_pages: int,
    page_size: int,
    checkpoint: Checkpoint,
):
    discovered_count = len(discovered_ids)
    completed_count = len(checkpoint.karar_set)
    missing = sorted(discovered_ids - checkpoint.karar_set)
    missing_pages = {}
    missing_set = set(missing)
    for page, ids in page_to_ids.items():
        page_missing = [karar_id for karar_id in ids if karar_id in missing_set]
        if page_missing:
            missing_pages[page] = page_missing

    if discovered_count != total_records:
        log.warning(f"Coverage uyarısı: listede {discovered_count}/{total_records} benzersiz karar bulundu")
    if completed_count < discovered_count:
        log.warning(f"Coverage uyarısı: işlenen karar sayısı {completed_count}/{discovered_count}")

    last_page_expected = total_records - ((total_pages - 1) * page_size)
    last_page_actual = page_counts.get(total_pages, 0)
    if last_page_expected > 0 and last_page_actual != last_page_expected:
        log.warning(f"Son sayfa anomalisi: beklenen {last_page_expected}, görülen {last_page_actual}")

    if missing:
        atomic_write_json(
            MISSING_REPORT_FILE,
            {
                "expected_total": total_records,
                "discovered_total": discovered_count,
                "completed_total": completed_count,
                "missing_total": len(missing),
                "missing_kararlar": missing,
                "missing_pages": missing_pages,
                "retry_list": missing,
            },
        )
        log.warning(f"Eksik karar raporu yazıldı: {MISSING_REPORT_FILE}")
    elif MISSING_REPORT_FILE.exists():
        MISSING_REPORT_FILE.unlink()


def _print_summary(checkpoint: Checkpoint):
    data = checkpoint.data
    log.info("=" * 60)
    log.info("TAMAMLANDI - Özet:")
    log.info(f"  Toplam karar : {data['toplam_karar']}")
    log.info(f"  Toplam PDF   : {data['toplam_pdf']}")
    total_size = sum(f.stat().st_size for f in OUT_DIR.rglob("*") if f.is_file())
    log.info(f"  Disk         : {total_size // 1024 // 1024} MB")
    log.info("=" * 60)


class HashRegistry(CoreHashRegistry):
    def __init__(self, path: Path):
        super().__init__(path, save_every=HASH_SAVE_EVERY)

    @property
    def data(self):
        return self.by_hash

    @property
    def id_index(self):
        return self.by_item_id

    def check_and_register(
        self,
        file_path: Path,
        karar_id: str,
        *,
        etag: str = "",
        last_modified: str = "",
    ) -> str | None:
        result = super().check_and_register(
            file_path,
            karar_id,
            etag=etag,
            last_modified=last_modified,
        )
        if result["status"] == "duplicate":
            return result["existing_item_id"]
        return None


class Checkpoint(CoreCheckpoint):
    def __init__(self, path: Path):
        super().__init__(path, save_every=CHECKPOINT_SAVE_EVERY)

    @property
    def karar_set(self):
        return self._completed_keys

    @property
    def page_set(self):
        return self._completed_pages

    @property
    def data(self):
        snap = self.snapshot()
        return {
            "tamamlanan_kararlar": snap["completed_keys"],
            "tamamlanan_sayfalar": snap["completed_pages"],
            "toplam_karar": snap["stats"]["completed_count"],
            "toplam_pdf": snap["stats"]["artifact_count"],
        }

    def is_karar_done(self, karar_id: str) -> bool:
        return self.is_done(karar_id)

    def mark_karar(self, karar_id: str, had_pdf: bool):
        self.mark(karar_id, had_artifact=had_pdf)


def make_session() -> requests.Session:
    return build_aym_session(base_url=BASE_URL)


def get_thread_session() -> requests.Session:
    return get_aym_thread_session("aym_siyasi_parti_downloader", make_session)


def build_pdf_urls(year: str, no: str) -> list[str]:
    return common_build_pdf_urls(year, no, PDF_URL_PATTERNS)


def extract_pdf_url_from_detail(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if "KararPDF" not in href:
            continue
        if href.startswith("/"):
            return BASE_URL + href
        if href.startswith("http"):
            return href
    return common_extract_pdf_url_from_detail(html, base_url=BASE_URL)


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    acceptable_statuses: set[int] | None = None,
    **kwargs,
) -> requests.Response:
    return common_request_with_retry(
        session,
        method,
        url,
        acceptable_statuses=acceptable_statuses or {200},
        max_retries=MAX_RETRIES,
        retry_delay=RETRY_DELAY,
        jitter_ratio=JITTER_RATIO,
        **kwargs,
    )


def tr_date_to_iso(date_str: str) -> str:
    return common_tr_date_to_iso(date_str)


def main():
    run_started_at = datetime.now()
    parser = argparse.ArgumentParser(description="AYM Siyasi Parti Kararlari Indirici")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--limit", type=int, default=0, help="Test: sadece N karar")
    parser.add_argument("--reset", action="store_true", help="Checkpoint sifirla")
    args = parser.parse_known_args()[0]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)

    checkpoint = Checkpoint(CHECKPOINT_FILE)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE)
    if args.reset:
        checkpoint.reset()
        log.info("Checkpoint sıfırlandı.")

    if not hash_registry.data:
        existing_pdfs = list(OUT_DIR.glob("*.pdf"))
        if existing_pdfs:
            log.info(f"Mevcut {len(existing_pdfs)} PDF hash registry'ye kaydediliyor...")
            for pdf in existing_pdfs:
                m = re.match(r"(\d+)-(\d+)-(\d+)\.pdf", pdf.name)
                if m:
                    karar_id = f"{m.group(1)}_{m.group(2)}_{m.group(3)}"
                    hash_registry.check_and_register(pdf, karar_id)
            hash_registry.flush()

    scan_session = make_session()
    total_records, total_pages, page_size = get_total_pages(scan_session)
    log.info(
        f"Toplam {total_records} kayıt / {total_pages} sayfa - "
        f"pipeline indirme başlıyor (fiili sayfa boyutu={page_size})..."
    )
    terminal.info("calistirma basladi", toplam_kayit=total_records, toplam_sayfa=total_pages, sayfa_boyutu=page_size, workers=args.workers, limit=args.limit or None)

    ok = skip = error = duplicate = 0
    total_submitted = 0
    discovered_ids: set[str] = set()
    page_to_ids: dict[int, list[str]] = {}
    page_counts: dict[int, int] = {}

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        limit_reached = False
        for page in range(1, total_pages + 1):
            if limit_reached:
                break
            try:
                kararlar = fetch_list_page(scan_session, page, total_pages)
                page_counts[page] = len(kararlar)
                page_to_ids[page] = [k["karar_id"] for k in kararlar]
                discovered_ids.update(k["karar_id"] for k in kararlar)
                log.info(f"Sayfa {page}/{total_pages}: {len(kararlar)} karar")
                terminal.progress("listeleme", current=page, total=total_pages, discovered=len(discovered_ids))
                checkpoint.mark_page(page)
                time.sleep(LIST_REQ_DELAY)
            except Exception as e:
                log.error(f"Sayfa {page} tarama hatası: {e}")
                kararlar = []

            page_futures = {}
            page_submitted = 0
            page_skipped = 0
            for karar in kararlar:
                if args.limit and total_submitted >= args.limit:
                    limit_reached = True
                    log.info(f"Limit ({args.limit}) doldu, yeni iş gönderimi durduruluyor...")
                    break
                if not checkpoint.is_karar_done(karar["karar_id"]):
                    future = pool.submit(isle_karar, None, karar, checkpoint, hash_registry)
                    page_futures[future] = karar
                    total_submitted += 1
                    page_submitted += 1
                else:
                    page_skipped += 1

            page_ok = page_error = page_duplicate = 0
            for future in as_completed(page_futures):
                result = future.result()
                if result == "ok":
                    ok += 1
                    page_ok += 1
                elif result == "skip":
                    skip += 1
                    page_skipped += 1
                elif result == "duplicate":
                    duplicate += 1
                    error += 1
                    page_duplicate += 1
                else:
                    error += 1
                    page_error += 1

            if kararlar:
                log.info(
                    f"Sayfa {page} tamamlandı: submit={page_submitted} "
                    f"skip={page_skipped} ok={page_ok} duplicate={page_duplicate} error={page_error}"
                )
                terminal.progress(
                    "belgeler",
                    current=min(total_submitted + skip, len(discovered_ids)),
                    total=max(len(discovered_ids), total_submitted + skip),
                    force=page == total_pages or limit_reached,
                    ok=ok,
                    skip=skip,
                    duplicate=duplicate,
                    error=error,
                )

        log.info("Tüm sayfalar tarandı.")

    checkpoint.flush()
    hash_registry.flush()
    _validate_coverage(
        discovered_ids=discovered_ids,
        page_to_ids=page_to_ids,
        page_counts=page_counts,
        total_records=total_records,
        total_pages=total_pages,
        page_size=page_size,
        checkpoint=checkpoint,
    )
    _print_summary(checkpoint)
    run_finished_at = datetime.now()
    completed_total = len(checkpoint.karar_set)
    failed_total = max(error - duplicate, 0)
    coverage_status = "tam" if completed_total == total_records else "eksik"
    write_json_artifact(
        OUT_DIR,
        "coverage_report.json",
        payload={
            "generated_at": run_finished_at.isoformat(),
            "summary": {
                "unit_count": 1,
                "tam": 1 if coverage_status == "tam" else 0,
                "eksik": 1 if coverage_status == "eksik" else 0,
                "fazla": 0,
                "bos_parse": 0,
                "hata": 0,
                "expected_total": total_records,
                "parsed_total": len(discovered_ids),
                "ok_total": ok,
                "skip_total": skip,
                "duplicate_total": duplicate,
                "fail_total": failed_total,
                "unknown_type_total": 0,
            },
            "items": [
                {
                    "source_key": "aym_siyasi_parti",
                    "source_label": "AYM Siyasi Parti",
                    "expected_count": total_records,
                    "parsed_count": completed_total,
                    "ok": ok,
                    "skip": skip,
                    "duplicate": duplicate,
                    "fail": failed_total,
                    "unknown_type": 0,
                    "coverage_status": coverage_status,
                    "has_failures": failed_total > 0,
                }
            ],
        },
    )
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="aym_siyasi_parti",
            manifest_scope="global",
            unit_type="collection",
            manifests=[{"unit_key": "all", "unit_label": "AYM Siyasi Parti", "document_count": len(discovered_ids)}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")
    write_run_summary(
        OUT_DIR,
        {
            "source": "aym_siyasi_parti",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if failed_total else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None},
            "scope": {"unit_type": "page", "units_total": total_pages, "units_processed": len(page_to_ids), "units_failed": 0},
            "documents": {
                "expected_total": total_records,
                "discovered_total": len(discovered_ids),
                "downloaded_ok": ok,
                "skipped": skip,
                "duplicates": duplicate,
                "failed": failed_total,
                "bytes_written": sum(f.stat().st_size for f in OUT_DIR.rglob("*.pdf")),
            },
            "coverage": {"status_counts": {"tam": 1 if coverage_status == "tam" else 0, "eksik": 1 if coverage_status == "eksik" else 0, "fazla": 0, "bos_parse": 0, "hata": 0}},
            "artifacts": {
                "coverage_report": "coverage_report.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "global",
            },
        },
    )
    terminal.summary(
        "calistirma tamamlandi",
        bulunan=len(discovered_ids),
        ok=ok,
        skip=skip,
        duplicate=duplicate,
        failed=failed_total,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
