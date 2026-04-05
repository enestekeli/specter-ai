#!/usr/bin/env python3
"""
AİHM / HUDOC Türkiye kararları indirici.

Kaynak:
  https://hudoc.echr.coe.int

Kapsam:
  - respondent: TUR
  - documentcollectionid2: JUDGMENTS + DECISIONS
  - languageisocode: ENG

Çıktı:
  data/raw/aihm_turkiye_kararlari/
    meta_{itemid}.json
    {itemid}.pdf
"""

import argparse
import hashlib
import json
import logging
import math
import os
import random
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    Checkpoint as CoreCheckpoint,
    HashRegistry as CoreHashRegistry,
    atomic_write_json,
    build_manifest_index,
    build_session as core_build_session,
    ensure_jsonl_artifact,
    get_thread_session as core_get_thread_session,
    request_with_retry as core_request_with_retry,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)


BASE_URL = "https://hudoc.echr.coe.int"
SEARCH_URL = BASE_URL + "/app/query/results"
DOC_URL = BASE_URL + "/eng?i={itemid}"
PDF_URL = BASE_URL + "/app/conversion/pdf?library=ECHR&id={itemid}"

QUERY = (
    "contentsitename:ECHR AND respondent:TUR AND "
    "(documentcollectionid2:JUDGMENTS OR documentcollectionid2:DECISIONS) "
    "AND languageisocode:ENG"
)
SELECT_FIELDS = (
    "itemid,docname,appno,respondent,doctype,judgementdate,decisiondate,"
    "importance,article,conclusion,documentcollectionid2,languageisocode,"
    "kpdate,originatingbody,representedby"
)

OUT_DIR = Path("data/raw/aihm_turkiye_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_aihm_turkiye.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_aihm_turkiye.json")
LOG_FILE = Path("logs/scrapers/aihm_turkiye_kararlari.log")
MISSING_REPORT_FILE = Path("logs/scrapers/missing_kararlar_aihm_turkiye.json")

PAGE_SIZE = 100
MAX_WORKERS = int(os.getenv("AIHM_MAX_WORKERS", "10"))
LIST_REQ_DELAY = float(os.getenv("AIHM_LIST_REQ_DELAY", "0.2"))
RETRY_DELAY = float(os.getenv("AIHM_RETRY_DELAY", "5.0"))
MAX_RETRIES = int(os.getenv("AIHM_MAX_RETRIES", "3"))
CHECKPOINT_SAVE_EVERY = int(os.getenv("AIHM_CHECKPOINT_SAVE_EVERY", "25"))
HASH_SAVE_EVERY = int(os.getenv("AIHM_HASH_SAVE_EVERY", "25"))
JITTER_RATIO = float(os.getenv("AIHM_JITTER_RATIO", "0.25"))
LOG_MAX_BYTES = int(os.getenv("AIHM_LOG_MAX_BYTES", str(5 * 1024 * 1024)))
LOG_BACKUP_COUNT = int(os.getenv("AIHM_LOG_BACKUP_COUNT", "5"))

_thread_local = threading.local()


log = setup_logger(
    __name__,
    log_file=LOG_FILE,
    level=logging.INFO,
    max_bytes=LOG_MAX_BYTES,
    backup_count=LOG_BACKUP_COUNT,
)


class HashRegistry:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data: dict = {}
        self.id_index: dict = {}
        self._dirty_ops = 0
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if raw.get("version") in (3, 4):
                self.data = raw.get("by_hash", {})
                self.id_index = raw.get("by_karar_id", {})
            elif "by_hash" in raw:
                self.data = raw.get("by_hash", {})
                self.id_index = raw.get("by_karar_id", {})
            else:
                self.data = raw
                self.id_index = {v["karar_id"]: k for k, v in raw.items() if "karar_id" in v}
        except Exception:
            pass

    def _save(self):
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(
            json.dumps(
                {"version": 4, "algo": "sha256", "by_hash": self.data, "by_karar_id": self.id_index},
                ensure_ascii=False,
            ),
            "utf-8",
        )
        tmp.replace(self.path)
        self._dirty_ops = 0

    def flush(self):
        with self.lock:
            if self._dirty_ops:
                self._save()

    @staticmethod
    def compute(file_path: Path) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def has_changed(self, file_path: Path, karar_id: str) -> bool:
        if karar_id not in self.id_index:
            return True
        return self.compute(file_path) != self.id_index[karar_id]

    def get_remote_meta(self, karar_id: str) -> dict:
        digest = self.id_index.get(karar_id)
        if not digest:
            return {}
        return self.data.get(digest, {})

    def update_remote_meta(self, karar_id: str, *, etag: str = "", last_modified: str = ""):
        if not etag and not last_modified:
            return
        with self.lock:
            digest = self.id_index.get(karar_id)
            if not digest or digest not in self.data:
                return
            meta = self.data[digest]
            changed = False
            if etag and meta.get("etag") != etag:
                meta["etag"] = etag
                changed = True
            if last_modified and meta.get("last_modified") != last_modified:
                meta["last_modified"] = last_modified
                changed = True
            if changed:
                self._dirty_ops += 1
                if self._dirty_ops >= HASH_SAVE_EVERY:
                    self._save()

    def check_and_register(self, file_path: Path, karar_id: str, *, etag: str = "", last_modified: str = "") -> str | None:
        digest = self.compute(file_path)
        with self.lock:
            if digest in self.data and self.data[digest]["karar_id"] != karar_id:
                return self.data[digest]["karar_id"]
            existing = self.data.get(digest, {})
            self.data[digest] = {
                "karar_id": karar_id,
                "path": str(file_path),
                "etag": etag or existing.get("etag", ""),
                "last_modified": last_modified or existing.get("last_modified", ""),
            }
            self.id_index[karar_id] = digest
            self._dirty_ops += 1
            if self._dirty_ops >= HASH_SAVE_EVERY:
                self._save()
            return None


class Checkpoint:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data = self._load()
        self.karar_set = set(self.data["tamamlanan_kararlar"])
        self.page_set = set(self.data["tamamlanan_sayfalar"])
        self._dirty_ops = 0

    def _load(self):
        if self.path.exists():
            try:
                return json.loads(self.path.read_text("utf-8"))
            except Exception:
                pass
        return {
            "tamamlanan_kararlar": [],
            "tamamlanan_sayfalar": [],
            "toplam_karar": 0,
            "toplam_pdf": 0,
        }

    def _save(self):
        self.data["tamamlanan_kararlar"] = sorted(self.karar_set)
        self.data["tamamlanan_sayfalar"] = sorted(self.page_set)
        self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        self._dirty_ops = 0

    def flush(self):
        with self.lock:
            if self._dirty_ops:
                self._save()

    def is_karar_done(self, karar_id: str) -> bool:
        return karar_id in self.karar_set

    def mark_karar(self, karar_id: str, had_pdf: bool):
        with self.lock:
            if karar_id not in self.karar_set:
                self.karar_set.add(karar_id)
                self.data["toplam_karar"] += 1
                if had_pdf:
                    self.data["toplam_pdf"] += 1
                self._dirty_ops += 1
                if self._dirty_ops >= CHECKPOINT_SAVE_EVERY:
                    self._save()

    def mark_page(self, page: int):
        with self.lock:
            if page not in self.page_set:
                self.page_set.add(page)
                self._dirty_ops += 1
                if self._dirty_ops >= CHECKPOINT_SAVE_EVERY:
                    self._save()

    def reset(self):
        with self.lock:
            self.data = {
                "tamamlanan_kararlar": [],
                "tamamlanan_sayfalar": [],
                "toplam_karar": 0,
                "toplam_pdf": 0,
            }
            self.karar_set = set()
            self.page_set = set()
            self._save()


def make_session() -> requests.Session:
    return core_build_session(
        base_url=BASE_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "application/json,text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,tr;q=0.8",
            "Referer": BASE_URL,
        },
    )


def get_thread_session() -> requests.Session:
    return core_get_thread_session("aihm_downloader", builder=make_session)


def _compute_backoff(attempt: int, retry_after: str | None = None) -> float:
    if retry_after:
        try:
            return max(float(retry_after), 0.0)
        except ValueError:
            pass
    base = RETRY_DELAY * (2 ** (attempt - 1))
    jitter = random.uniform(0, base * JITTER_RATIO)
    return base + jitter


def request_with_retry(session: requests.Session, method: str, url: str, *, acceptable_statuses: set[int] | None = None, **kwargs) -> requests.Response:
    acceptable_statuses = acceptable_statuses or {200}
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            timeout = kwargs.pop("timeout", 30)
            r = session.request(method=method, url=url, timeout=timeout, **kwargs)
            if r.status_code in acceptable_statuses:
                return r
            if r.status_code == 429 or 500 <= r.status_code < 600:
                if attempt == MAX_RETRIES:
                    return r
                delay = _compute_backoff(attempt, r.headers.get("Retry-After"))
                log.warning(f"Retry {attempt}/{MAX_RETRIES - 1} | HTTP {r.status_code} | {url} | {delay:.1f}s bekleniyor")
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r
        except Exception as e:
            if attempt == MAX_RETRIES:
                raise
            delay = _compute_backoff(attempt)
            log.warning(f"Retry {attempt}/{MAX_RETRIES - 1} | İstek hatası | {url} | {e} | {delay:.1f}s sonra tekrar")
            time.sleep(delay)


def build_search_params(start: int, length: int) -> dict[str, str]:
    return {
        "query": QUERY,
        "select": SELECT_FIELDS,
        "sort": "kpdate descending",
        "start": str(start),
        "length": str(length),
        "rankingModelId": "11111111-0000-0000-0000-000000000000",
    }


def fetch_results_page(session: requests.Session, page: int) -> tuple[int, list[dict]]:
    start = (page - 1) * PAGE_SIZE
    r = request_with_retry(
        session,
        "GET",
        SEARCH_URL,
        acceptable_statuses={200},
        params=build_search_params(start, PAGE_SIZE),
        timeout=60,
    )
    data = r.json()
    total = int(data.get("resultcount", 0))
    kararlar = []
    for row in data.get("results", []):
        cols = row.get("columns", {})
        itemid = cols.get("itemid", "").strip()
        if not itemid:
            continue
        kararlar.append(
            {
                "itemid": itemid,
                "karar_id": itemid,
                "url": DOC_URL.format(itemid=itemid),
                "pdf_url": PDF_URL.format(itemid=itemid),
                "kategori": "aihm_turkiye",
                "dokuman_turu": "JUDGMENT" if "JUDGMENTS" in cols.get("documentcollectionid2", "") else "DECISION",
                "docname": cols.get("docname", ""),
                "appno": cols.get("appno", ""),
                "respondent": cols.get("respondent", ""),
                "doctype": cols.get("doctype", ""),
                "judgementdate": cols.get("judgementdate", ""),
                "decisiondate": cols.get("decisiondate", ""),
                "importance": cols.get("importance", ""),
                "article": cols.get("article", ""),
                "conclusion": cols.get("conclusion", ""),
                "documentcollectionid2": cols.get("documentcollectionid2", ""),
                "languageisocode": cols.get("languageisocode", ""),
                "kpdate": cols.get("kpdate", ""),
                "originatingbody": cols.get("originatingbody", ""),
                "representedby": cols.get("representedby", ""),
            }
        )
    return total, kararlar


def get_total_pages(session: requests.Session) -> tuple[int, int]:
    total, kararlar = fetch_results_page(session, 1)
    page_size = max(1, len(kararlar) or PAGE_SIZE)
    last_page = max(1, math.ceil(total / page_size))
    log.info(f"Toplam {total} karar, {last_page} sayfa ({page_size}/sayfa)")
    return total, last_page


def download_pdf(session: requests.Session, karar: dict, out_path: Path, hash_registry: HashRegistry) -> str:
    last_error = None
    r = None
    try:
        r = request_with_retry(
            session,
            "GET",
            karar["pdf_url"],
            acceptable_statuses={200, 204, 404},
            timeout=60,
            stream=True,
        )
        if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
            etag = r.headers.get("ETag", "")
            last_modified = r.headers.get("Last-Modified", "")
            with open(out_path, "wb") as f:
                for chunk in r.iter_content(65536):
                    f.write(chunk)
            orig = hash_registry.check_and_register(
                out_path,
                karar["karar_id"],
                etag=etag,
                last_modified=last_modified,
            )
            if orig:
                out_path.unlink(missing_ok=True)
                return f"duplicate:{orig}"
            return "ok"
        if r.status_code == 204:
            last_error = "status=204"
            return "not_found"
        last_error = f"status={r.status_code}"
    except Exception as e:
        last_error = str(e)
    finally:
        if r is not None:
            r.close()
    log.warning(f"PDF yok/indirilemedi: {karar['karar_id']} | {last_error}")
    return "not_found" if (last_error or "").startswith("status=404") else "error"


def register_existing_pdf(pdf_path: Path, karar_id: str, hash_registry: HashRegistry) -> str:
    orig = hash_registry.check_and_register(pdf_path, karar_id)
    if orig:
        return f"duplicate:{orig}"
    return "exists"


def check_remote_pdf_change(session: requests.Session, karar: dict, hash_registry: HashRegistry) -> str:
    karar_id = karar["karar_id"]
    remote_meta = hash_registry.get_remote_meta(karar_id)
    headers = {}
    if remote_meta.get("etag"):
        headers["If-None-Match"] = remote_meta["etag"]
    if remote_meta.get("last_modified"):
        headers["If-Modified-Since"] = remote_meta["last_modified"]
    r = None
    try:
        r = request_with_retry(
            session,
            "GET",
            karar["pdf_url"],
            acceptable_statuses={200, 204, 304, 404},
            timeout=30,
            stream=True,
            headers=headers,
        )
        if r.status_code == 304:
            return "not_modified"
        if r.status_code in {204, 404}:
            return "not_found"
        if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
            etag = r.headers.get("ETag", "")
            last_modified = r.headers.get("Last-Modified", "")
            hash_registry.update_remote_meta(karar_id, etag=etag, last_modified=last_modified)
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
    return "unknown"


def isle_karar(
    session: requests.Session | None,
    karar: dict,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    *,
    remote_check: bool = True,
) -> str:
    session = session or get_thread_session()
    karar_id = karar["karar_id"]
    if checkpoint.is_karar_done(karar_id):
        return "skip"

    meta_path = OUT_DIR / f"meta_{karar_id}.json"
    pdf_path = OUT_DIR / f"{karar_id}.pdf"

    try:
        if not meta_path.exists():
            meta = dict(karar)
            atomic_write_json(meta_path, meta)
        else:
            meta = json.loads(meta_path.read_text("utf-8"))

        pdf_status = "exists"
        if not pdf_path.exists():
            pdf_status = download_pdf(session, karar, pdf_path, hash_registry)
        elif karar_id not in hash_registry.id_index:
            pdf_status = register_existing_pdf(pdf_path, karar_id, hash_registry)
        elif remote_check:
            remote_status = check_remote_pdf_change(session, karar, hash_registry)
            if remote_status == "changed" or hash_registry.has_changed(pdf_path, karar_id):
                log.info(f"PDF değişikliği tespit edildi, yeniden indiriliyor: {karar_id}")
                pdf_path.unlink(missing_ok=True)
                pdf_status = download_pdf(session, karar, pdf_path, hash_registry)
            elif remote_status == "not_found":
                pdf_status = "not_found"
        else:
            pdf_status = "exists"

        had_pdf = pdf_status in ("ok", "exists")
        if pdf_status.startswith("duplicate:"):
            meta["duplicate_of"] = pdf_status.split(":", 1)[1]
            atomic_write_json(meta_path, meta)
            checkpoint.mark_karar(karar_id, False)
            log.info(f"DUPLICATE {karar_id} -> {meta['duplicate_of']}")
            return "duplicate"

        checkpoint.mark_karar(karar_id, had_pdf)
        log.info(f"OK {karar_id}")
        return "ok"
    except Exception as e:
        log.error(f"Hata: {karar_id} | {e}")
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

    def check_and_register(self, file_path: Path, karar_id: str, *, etag: str = "", last_modified: str = "") -> str | None:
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


def request_with_retry(session: requests.Session, method: str, url: str, *, acceptable_statuses: set[int] | None = None, **kwargs) -> requests.Response:
    return core_request_with_retry(
        session,
        method,
        url,
        acceptable_statuses=acceptable_statuses or {200},
        timeout=kwargs.pop("timeout", 30),
        max_retries=MAX_RETRIES,
        backoff_base=RETRY_DELAY,
        jitter_ratio=JITTER_RATIO,
        **kwargs,
    )


def main():
    run_started_at = datetime.now()
    parser = argparse.ArgumentParser(description="AİHM Türkiye Kararları İndirici")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--limit", type=int, default=0, help="Test: sadece N karar")
    parser.add_argument("--reset", action="store_true", help="Checkpoint sıfırla")
    parser.set_defaults(fast=True)
    parser.add_argument("--no-fast", dest="fast", action="store_false", help="Hız modunu kapat")
    parser.add_argument("--no-remote-check", action="store_true", help="Uzak PDF değişiklik kontrolünü kapat")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)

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
                karar_id = pdf.stem
                hash_registry.check_and_register(pdf, karar_id)
            hash_registry.flush()
            log.info(f"Hash registry hazır: {len(hash_registry.data)} kayıt.")

    scan_session = make_session()
    total_records, total_pages = get_total_pages(scan_session)
    log.info(f"Toplam {total_records} kayıt / {total_pages} sayfa - indirme başlıyor...")

    list_req_delay = 0.05 if args.fast else LIST_REQ_DELAY
    remote_check_enabled = not (args.fast or args.no_remote_check)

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
                _, kararlar = fetch_results_page(scan_session, page)
                page_counts[page] = len(kararlar)
                page_to_ids[page] = [k["karar_id"] for k in kararlar]
                discovered_ids.update(page_to_ids[page])
                log.info(f"Sayfa {page}/{total_pages}: {len(kararlar)} karar")
                checkpoint.mark_page(page)
                time.sleep(list_req_delay)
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
                    future = pool.submit(
                        isle_karar,
                        None,
                        karar,
                        checkpoint,
                        hash_registry,
                        remote_check=remote_check_enabled,
                    )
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

        log.info("Tüm sayfalar tarandı.")

    checkpoint.flush()
    hash_registry.flush()
    if args.limit:
        log.info("Limit modu: coverage raporu atlandı.")
    else:
        _validate_coverage(
            discovered_ids,
            page_to_ids,
            page_counts,
            total_records,
            total_pages,
            PAGE_SIZE,
            checkpoint,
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
                    "source_key": "aihm_turkiye",
                    "source_label": "AIHM Turkiye",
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
            source="aihm_turkiye",
            manifest_scope="global",
            unit_type="collection",
            manifests=[{"unit_key": "all", "unit_label": "AIHM Turkiye", "document_count": len(discovered_ids)}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")
    write_run_summary(
        OUT_DIR,
        {
            "source": "aihm_turkiye",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if failed_total else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"limit": args.limit or None, "fast": args.fast, "remote_check": remote_check_enabled},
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


if __name__ == "__main__":
    main()
