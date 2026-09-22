#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Specter.ai — mevzuat.gov.tr Async Downloader v2
================================================
Eski async/aiohttp mimarisi temel alınarak yeni scraper'ın tüm özellikleri
entegre edilmiştir.

Mimari: aiohttp + aiofiles + BeautifulSoup (async, tek ClientSession)
Özellikler:
  - MEVZUAT_TURLERI tür kodları + tur bazlı dizinler
  - HashRegistry v3 (SHA-256 dual-index, duplicate + değişiklik tespiti)
  - Checkpoint (listed_count + tur bazlı istatistikler)
  - RemovedDocsRegistry (JSONL event log)
  - validate_pdf / validate_doc / validate_html_document
  - Atomik yazım (.part → .replace())
  - Meta JSON + manifest per tur
  - direct_url (tur 22 CB Genelgesi vb.)
  - BROWSE_URL_FMT fallback (url=null satırlar)
  - GeneratePdf desteği (browse fallback zinciri)
  - BeautifulSoup browse sayfası parse
  - Sabit 12 eş zamanlı indirme + --dry-run, --reset argümanları

Kullanım:
  python scrapers/mevzuatgov.py
  python scrapers/mevzuatgov.py --dry-run
  python scrapers/mevzuatgov.py --reset
"""

import re
import json
import asyncio
import hashlib
import logging
import argparse
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import aiofiles
import aiohttp
from bs4 import BeautifulSoup
ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    build_manifest_index,
    detect_download_extension,
    ensure_jsonl_artifact,
    metadata_json_path,
    TerminalReporter,
    write_json_artifact,
    write_run_summary,
)

# ─── Konfigürasyon ────────────────────────────────────────────────────────────

BASE_URL        = "https://www.mevzuat.gov.tr"
LIST_URL        = BASE_URL + "/Anasayfa/MevzuatDatatable"
PDF_URL_FMT     = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.pdf"
DOC_URL_FMT     = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.doc"
BROWSE_URL_FMT  = BASE_URL + "/mevzuat?MevzuatNo={no}&MevzuatTur={tur}&MevzuatTertip={tertip}"

DATA_DIR            = Path("data/raw/mevzuatlar/mevzuatgov")
CHECKPOINT_FILE     = Path("data/registry/.checkpoint_mevzuatgov.json")
HASH_REGISTRY_FILE  = Path("data/registry/.hash_registry_mevzuatgov.json")
REMOVED_DOCS_FILE   = Path("data/registry/removed_docs_mevzuatgov.jsonl")
COVERAGE_REPORT_FILE = Path("data/registry/mevzuatgov_coverage_report.json")
LOG_FILE            = "logs/scrapers/mevzuatgov.log"

PAGE_SIZE    = 100
FILE_CONC    = 12      # sabit eş zamanlı indirme
TIMEOUT      = aiohttp.ClientTimeout(total=60, connect=15)
MAX_RETRY    = 3
FLUSH_EVERY  = 500

# ─── Mevzuat Türleri ──────────────────────────────────────────────────────────

MEVZUAT_TURLERI: dict[int, dict] = {
    1:  {"ad": "Kanun",                          "slug": "kanun"},
    2:  {"ad": "Tüzük",                           "slug": "tuzuk"},
    3:  {"ad": "Yönetmelik",                      "slug": "yonetmelik"},
    4:  {"ad": "Kanun Hükmünde Kararname",        "slug": "khk"},
    5:  {"ad": "Mülga Kanun",                     "slug": "mulga_kanun"},
    6:  {"ad": "Geçici Tüzük",                    "slug": "gecici_tuzuk"},
    7:  {"ad": "Kurum ve Kuruluş Yönetmeliği",   "slug": "kurum_yonetmeligi"},
    8:  {"ad": "Üniversite Yönetmeliği",          "slug": "universite_yonetmeligi"},
    9:  {"ad": "Tebliğ",                          "slug": "teblig"},
    10: {"ad": "BKK Yönetmeliği",                 "slug": "bkk_yonetmeligi"},
    17: {"ad": "İç Tüzük",                        "slug": "ictuzuk"},
    19: {"ad": "Cumhurbaşkanlığı Kararnamesi",    "slug": "cbk"},
    20: {"ad": "Cumhurbaşkanı Kararı",            "slug": "cb_karari"},
    21: {"ad": "Cumhurbaşkanlığı Yönetmeliği",   "slug": "cby"},
    22: {"ad": "Cumhurbaşkanlığı Genelgesi",      "slug": "cb_genelge"},
}

_DT_COLUMNS = [
    "mevzuatNo", "mevAdi", "mevzuatTur",
    "mevzuatTertip", "resmiGazeteTarihi", "resmiGazeteSayisi", "kabulTarih",
]

_DIRECT_EXT_RE = re.compile(r'\.(pdf|doc)$', re.IGNORECASE)
BROWSE_LINK_RE  = re.compile(r'href=["\']([^"\']*MevzuatMetin[^"\']+\.(pdf|doc))["\']', re.IGNORECASE)
GENERATE_PDF_RE = re.compile(r'href=["\']([^"\']*GeneratePdf[^"\']*)["\']', re.IGNORECASE)
terminal = TerminalReporter("mevzuatgov", throttle_seconds=0.4)


# ─── Yardımcı ─────────────────────────────────────────────────────────────────

def slugify(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    text = text.translate(tr_map).lower()
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "_", text)
    return text.strip("_")[:60]


def parse_date_dmY(raw: str) -> str | None:
    if not raw:
        return None
    m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", raw.strip())
    if m:
        return f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
    return None


def tur_slug_for(tur_kodu: int) -> str:
    info = MEVZUAT_TURLERI.get(tur_kodu)
    return info["slug"] if info else f"diger_tur{tur_kodu}"


def tur_adi_for(tur_kodu: int) -> str:
    info = MEVZUAT_TURLERI.get(tur_kodu)
    return info["ad"] if info else f"Bilinmeyen Tur {tur_kodu}"


# ─── Validasyon ───────────────────────────────────────────────────────────────

def validate_pdf(data: bytes) -> bool:
    return data[:4] == b"%PDF"


def validate_doc(data: bytes) -> bool:
    if len(data) < 4:
        return False
    stripped = data.lstrip(b"\xef\xbb\xbf\xff\xfe\xfe\xff\r\n ")
    if stripped[:1] == b"<":
        return False
    magic = data[:4]
    return (
        magic[:2] == b"PK"
        or magic == b"\xd0\xcf\x11\xe0"
        or magic[:4] == b"{\\rt"
        or magic[:4] == b"{\rt"
    )


def extract_text_from_html(data: bytes) -> str:
    """Mevzuat.gov.tr HTML sayfasından düz metin çıkar (UTF-8).
    Tek dosya standardı: HTML kaydedilmez, yalnızca .txt saklanır.
    """
    soup = BeautifulSoup(data.decode("utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style", "head", "nav", "footer"]):
        tag.decompose()
    body = soup.find("body") or soup
    satirlar = []
    for el in body.find_all(["p", "div", "td", "li", "h1", "h2", "h3", "h4", "span"]):
        metin = el.get_text(separator=" ", strip=True)
        if len(metin) > 10:
            satirlar.append(metin)
    seen: set[str] = set()
    unique = []
    for s in satirlar:
        if s not in seen:
            seen.add(s)
            unique.append(s)
    return "\n".join(unique)


def validate_html_document(data: bytes) -> bool:
    if not data:
        return False
    sample = data[:32768]
    stripped = sample.lstrip(b"\xef\xbb\xbf\xff\xfe\xfe\xff\r\n ")
    if not stripped.startswith(b"<"):
        return False
    text = sample.decode("utf-8", errors="ignore").lower()
    blocked = (
        "bakım", "bakim", "maintenance", "hizmet dışı", "hizmet disi",
        "geçici olarak hizmet verem", "gecici olarak hizmet verem",
        "bir hata oluştu", "bir hata olustu", "request rejected", "access denied",
    )
    if any(m in text for m in blocked):
        return False
    positive = ("mevzuatno", "mevzuat no", "resmi gazete", "resmî gazete",
                 "değişiklik", "degisiklik", "madde")
    return "<html" in text and any(m in text for m in positive)


def classify_fetch_failure(status_code: int | None, first_bytes: bytes | None) -> str:
    if status_code is None:
        return "request_failed"
    if status_code == 404:
        return "no_file"
    if status_code == 503:
        return "maintenance"
    if status_code == 429:
        return "blocked"
    if status_code in (500, 502, 504):
        return "invalid_response"
    if first_bytes is not None:
        stripped = first_bytes.lstrip(b"\xef\xbb\xbf\xff\xfe\xfe\xff\r\n ")
        if stripped[:1] == b"<":
            text = first_bytes[:500].decode("utf-8", errors="replace").lower()
            if "bakım" in text or "bakim" in text or "maintenance" in text:
                return "maintenance"
            return "html_error"
        if len(first_bytes) == 0:
            return "invalid_response"
    return "invalid_response"


# ─── RemovedDocsRegistry ─────────────────────────────────────────────────────

class RemovedDocsRegistry:
    def __init__(self, path: Path):
        self.path  = path
        self.lock  = asyncio.Lock()
        self.state: dict[str, str] = {}
        self._load_sync()

    def _load_sync(self):
        if not self.path.exists():
            return
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = json.loads(line)
                        doc_id = entry.get("doc_id")
                        event  = entry.get("event")
                        if doc_id and event in ("removed", "restored"):
                            self.state[doc_id] = event
                    except Exception:
                        pass
        except Exception:
            pass

    def _append_sync(self, entry: dict):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    async def record_removed(self, doc_id: str, tur_slug: str, tur_adi: str, baslik: str):
        async with self.lock:
            if self.state.get(doc_id) == "removed":
                return
            entry = {
                "event": "removed", "doc_id": doc_id,
                "tur_slug": tur_slug, "tur_adi": tur_adi,
                "baslik": baslik, "timestamp": datetime.now().isoformat(),
            }
            await asyncio.to_thread(self._append_sync, entry)
            self.state[doc_id] = "removed"

    async def record_restored(self, doc_id: str, tur_slug: str, tur_adi: str, baslik: str):
        async with self.lock:
            if self.state.get(doc_id) != "removed":
                return
            entry = {
                "event": "restored", "doc_id": doc_id,
                "tur_slug": tur_slug, "tur_adi": tur_adi,
                "baslik": baslik, "timestamp": datetime.now().isoformat(),
            }
            await asyncio.to_thread(self._append_sync, entry)
            self.state[doc_id] = "restored"

    @property
    def removed_count(self) -> int:
        return sum(1 for v in self.state.values() if v == "removed")

    @property
    def restored_count(self) -> int:
        return sum(1 for v in self.state.values() if v == "restored")


# ─── HashRegistry v3 ─────────────────────────────────────────────────────────

class HashRegistry:
    def __init__(self, path: Path):
        self.path      = path
        self.lock      = asyncio.Lock()
        self.data:      dict[str, dict] = {}
        self.doc_index: dict[str, str]  = {}
        self._load_sync()

    def _load_sync(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if raw.get("version") == 3:
                self.data      = raw.get("by_hash", {})
                self.doc_index = raw.get("by_doc_id", {})
            elif "by_hash" in raw:
                self.data      = raw.get("by_hash", {})
                self.doc_index = raw.get("by_doc_id", {})
            else:
                self.data      = raw
                self.doc_index = {v["doc_id"]: k for k, v in raw.items() if "doc_id" in v}
        except Exception:
            pass

    def _save_sync(self, data_snap: dict, doc_index_snap: dict):
        tmp = Path(str(self.path) + ".tmp")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(
            json.dumps({"version": 3, "algo": "sha256",
                        "by_hash": data_snap, "by_doc_id": doc_index_snap},
                       ensure_ascii=False),
            "utf-8",
        )
        tmp.replace(self.path)

    @staticmethod
    def compute_sync(file_path: Path) -> str:
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    async def get_known_hash(self, doc_id: str) -> str | None:
        async with self.lock:
            return self.doc_index.get(doc_id)

    async def check_part_and_register(
        self, part_path: Path, final_path: Path, doc_id: str, tur: str, digest: str
    ) -> str | None:
        """digest streaming sırasında hesaplandı. Duplicate → orijinal yol döner."""
        snapshot = None
        async with self.lock:
            if digest in self.data and self.data[digest]["doc_id"] != doc_id:
                return self.data[digest]["path"]
            old_digest = self.doc_index.get(doc_id)
            if old_digest and old_digest != digest and old_digest in self.data:
                del self.data[old_digest]
            self.data[digest]      = {"doc_id": doc_id, "path": str(final_path),
                                      "tur": tur, "size": None, "mtime": None}
            self.doc_index[doc_id] = digest
            if len(self.data) % 10 == 0:
                snapshot = (dict(self.data), dict(self.doc_index))
        if snapshot:
            await asyncio.to_thread(self._save_sync, snapshot[0], snapshot[1])
        return None

    async def deregister(self, doc_id: str, digest: str):
        async with self.lock:
            if self.doc_index.get(doc_id) == digest:
                del self.doc_index[doc_id]
            if digest in self.data and self.data[digest]["doc_id"] == doc_id:
                del self.data[digest]

    async def flush(self):
        async with self.lock:
            snap = (dict(self.data), dict(self.doc_index))
        await asyncio.to_thread(self._save_sync, snap[0], snap[1])


# ─── Checkpoint ───────────────────────────────────────────────────────────────

class Checkpoint:
    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()
        self.data = self._load_sync()

    def _load_sync(self) -> dict:
        if self.path.exists():
            try:
                with open(self.path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "tamamlandi":     False,
            "listed_count":   0,
            "downloaded_ok":  0,
            "toplam_byte":    0,
            "tur_stats":      {},
            "baslangic":      datetime.now().isoformat(),
            "son_guncelleme": None,
        }

    def _save_sync(self):
        self.data["son_guncelleme"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)

    async def guncelle(self, listed_count: int, tur_stats: dict, toplam_byte: int, tamamlandi: bool = False):
        async with self.lock:
            self.data["listed_count"]  = listed_count
            self.data["downloaded_ok"] = sum(v.get("ok", 0) for v in tur_stats.values())
            self.data["toplam_byte"]   = toplam_byte
            self.data["tur_stats"]     = tur_stats
            self.data["tamamlandi"]    = tamamlandi
            await asyncio.to_thread(self._save_sync)

    @property
    def stats(self) -> dict:
        return {
            "listed":     self.data.get("listed_count",  0),
            "ok":         self.data.get("downloaded_ok", 0),
            "mb":         round(self.data["toplam_byte"] / 1024 / 1024, 1),
            "tamamlandi": self.data.get("tamamlandi", False),
        }


class CoverageReport:
    def __init__(self, path: Path):
        self.path = path
        self.lock = asyncio.Lock()
        self.data = {
            "generated_at": None,
            "summary": {},
            "per_type": [],
        }

    async def finalize(self, per_type: list[dict], summary: dict):
        async with self.lock:
            self.data = {
                "generated_at": datetime.now().isoformat(),
                "summary": summary,
                "per_type": per_type,
            }
            await asyncio.to_thread(self._save_sync)

    def _save_sync(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)


# ─── Loglama ──────────────────────────────────────────────────────────────────

def setup_logging():
    Path("logs/scrapers").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(LOG_FILE, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )


logger = logging.getLogger("mevzuatgov")


# ─── HTTP Yardımcıları ────────────────────────────────────────────────────────

def build_session_headers() -> dict:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": BASE_URL + "/",
    }


async def fetch_with_retry(
    session: aiohttp.ClientSession,
    url: str,
    retries: int = MAX_RETRY,
    method: str = "GET",
    json_body: dict | None = None,
) -> tuple[int | None, bytes | None]:
    """
    GET veya POST isteği, retry ile.
    Returns: (status_code, body_bytes) veya (None, None) hata durumunda.
    """
    for attempt in range(1, retries + 1):
        try:
            if method == "POST":
                cm = session.post(url, json=json_body, timeout=TIMEOUT)
            else:
                cm = session.get(url, timeout=TIMEOUT)
            async with cm as r:
                if r.status == 200:
                    try:
                        data = await r.read()
                        return 200, data
                    except Exception:
                        pass
                elif r.status == 404:
                    return 404, None
                elif r.status == 429:
                    wait = 20 * attempt
                    logger.warning(f"Rate limit: {wait}s bekleniyor — {url}")
                    await asyncio.sleep(wait)
                    continue
                else:
                    return r.status, None
        except asyncio.TimeoutError:
            logger.debug(f"Timeout (deneme {attempt}/{retries}): {url}")
        except aiohttp.ClientError as e:
            logger.debug(f"İstek hatası (deneme {attempt}/{retries}): {e}")
        if attempt < retries:
            await asyncio.sleep(2 * attempt)
    return None, None


async def stream_download(
    session: aiohttp.ClientSession,
    url: str,
    dest: Path,
    check_pdf: bool = False,
    validate_fn=None,
) -> tuple[int, str, str, str] | None:
    """
    URL'yi chunk'lar halinde dest'e yaz; SHA-256'yı aynı anda hesapla.
    İlk chunk kontrolü başarısız → None döner (dest silinir).
    Returns: (total_bytes, hex_digest, detected_ext, content_type) veya None.
    """
    h       = hashlib.sha256()
    total   = 0
    first   = True
    first_bytes: bytes | None = None
    detected_ext = ".bin"
    content_type = ""

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        async with session.get(url, timeout=TIMEOUT) as r:
            if r.status != 200:
                return None
            content_type = r.headers.get("Content-Type", "")
            async with aiofiles.open(dest, "wb") as fh:
                async for chunk in r.content.iter_chunked(65536):
                    if not chunk:
                        continue
                    if first:
                        first = False
                        first_bytes = chunk[:512]
                        detected_ext = detect_download_extension(first_bytes, content_type, url)
                        if check_pdf and not validate_pdf(chunk):
                            return None
                        if validate_fn and not validate_fn(chunk):
                            return None
                    await fh.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        return None

    if total == 0:
        dest.unlink(missing_ok=True)
        return None
    return total, h.hexdigest(), detected_ext, content_type


# ─── Browse Sayfası ───────────────────────────────────────────────────────────

async def fetch_browse_links(
    session: aiohttp.ClientSession,
    browse_url: str,
) -> list[tuple[str, str]]:
    """
    Browse sayfasını çek, BeautifulSoup ile parse et.
    Returns: [(url, ext), ...]

    Öncelik:
      1. MevzuatMetin doğrudan dosya linkleri
      2. GeneratePdf linkleri (yalnızca #1 yoksa)
    """
    if not browse_url:
        return []
    try:
        status, data = await fetch_with_retry(session, browse_url)
        if status != 200 or not data:
            return []

        html = data.decode("utf-8", errors="ignore")
        soup = BeautifulSoup(html, "html.parser")
        links: list[tuple[str, str]] = []

        # 1. MevzuatMetin doğrudan dosya linkleri
        for href, ext in BROWSE_LINK_RE.findall(html):
            if not href.startswith("http"):
                href = BASE_URL + href
            links.append((href, ext.lower()))

        # 2. GeneratePdf — doğrudan link bulunamazsa
        if not links:
            for a in soup.find_all("a", href=re.compile("GeneratePdf", re.I)):
                href = a.get("href", "")
                if not href.startswith("http"):
                    href = BASE_URL + href
                links.append((href, "pdf"))

        return links
    except Exception:
        return []


# ─── DataTables API ───────────────────────────────────────────────────────────

def build_dt_body(start: int, length: int, draw: int = 1) -> dict:
    return {
        "draw":   draw,
        "start":  start,
        "length": length,
        "search": {"value": "", "regex": False},
        "order":  [{"column": 0, "dir": "asc"}],
        "columns": [
            {"data": col, "name": "", "searchable": True, "orderable": True,
             "search": {"value": "", "regex": False}}
            for col in _DT_COLUMNS
        ],
        "parameters": {
            "AranacakIfade": "",
            "AranacakYer":   "Baslik",
            "TamCumle":      False,
            "MevzuatTur":    0,
            "GenelArama":    True,
        },
    }


async def fetch_all_doc_list(session: aiohttp.ClientSession, limit: int | None = None) -> list[dict]:
    """
    DataTables API'yi paginate ederek tüm dokümanları çek.
    MevzuatTur=0, GenelArama=True.
    """
    docs:  list[dict] = []
    start: int        = 0
    draw:  int        = 1
    total: int | None = None

    # Warmup
    try:
        async with session.get(BASE_URL + "/aramasonuc", timeout=TIMEOUT):
            pass
    except Exception:
        pass

    while True:
        if start > 0:
            page_num = start // PAGE_SIZE
            if page_num % 10 == 0:
                await asyncio.sleep(3.0)
            else:
                await asyncio.sleep(0.8)
        else:
            await asyncio.sleep(0.2)

        body   = build_dt_body(start, PAGE_SIZE, draw)
        status, data = await fetch_with_retry(session, LIST_URL, method="POST", json_body=body)

        if status is None or data is None:
            logger.error(f"  [GENEL] API yanıt vermedi (start={start})")
            break

        if status in (400, 403):
            logger.info(f"  [GENEL] HTTP {status}, session yenileniyor...")
            try:
                async with session.get(BASE_URL + "/", timeout=TIMEOUT):
                    pass
            except Exception:
                pass
            draw += 1
            body   = build_dt_body(start, PAGE_SIZE, draw)
            status, data = await fetch_with_retry(session, LIST_URL, method="POST", json_body=body)
            if status != 200 or data is None:
                logger.error("  [GENEL] Session yenilemesi sonrası da başarısız")
                return []

        try:
            payload = json.loads(data)
        except Exception as e:
            logger.warning(f"  [GENEL] JSON parse hatası (start={start}): {e}")
            # Recovery: artan bekleme + yeniden dene
            recovered = False
            for retry_n in range(1, 4):
                wait = 10 * retry_n
                logger.info(f"  [GENEL] Recovery: {wait}s bekleniyor (retry {retry_n}/3)...")
                await asyncio.sleep(wait)
                try:
                    async with session.get(BASE_URL + "/", timeout=TIMEOUT):
                        pass
                except Exception:
                    pass
                draw += 1
                body = build_dt_body(start, PAGE_SIZE, draw)
                s2, d2 = await fetch_with_retry(session, LIST_URL, method="POST", json_body=body)
                if s2 == 200 and d2:
                    try:
                        payload = json.loads(d2)
                        recovered = True
                        logger.info(f"  [GENEL] Recovery başarılı (retry {retry_n})")
                        break
                    except Exception:
                        pass
            if not recovered:
                logger.error("  [GENEL] 3 retry sonrası da JSON hatası — listeleme durduruluyor")
                break

        if total is None:
            total = payload.get("recordsTotal", 0)
            logger.info(f"  [GENEL] Toplam {total} doküman bulundu (GenelArama=True)")

        batch = payload.get("data", [])
        if not batch:
            break

        for row in batch:
            no     = str(row.get("mevzuatNo",    "")).strip()
            tertip = str(row.get("mevzuatTertip", "5")).strip()
            adi    = str(row.get("mevAdi",        "")).strip()

            if not no:
                continue

            _tur_raw = row.get("mevzuatTur")
            if _tur_raw is None:
                continue
            row_tur = int(_tur_raw)

            doc_id   = f"{row_tur}.{tertip}.{no}"
            _url_raw = row.get("url")
            url_str  = str(_url_raw).strip() if _url_raw else ""

            # API 'url' alanı tür'e göre farklı anlam taşır:
            # • Tam http + .pdf/.doc → direct_url (tur 22 CB Genelgesi vb.)
            # • Tam http (browse sayfası) → browse_url olarak kullan
            # • Relative URL → BASE_URL + "/" + url_str
            # • Boş / null → BROWSE_URL_FMT ile oluştur
            if url_str and url_str.lower().startswith("http") and _DIRECT_EXT_RE.search(url_str):
                direct_url     = url_str
                browse_url_val = BROWSE_URL_FMT.format(tur=row_tur, tertip=tertip, no=no)
            elif url_str and url_str.lower().startswith("http"):
                direct_url     = ""
                browse_url_val = url_str
            elif url_str:
                direct_url     = ""
                browse_url_val = BASE_URL + "/" + url_str
            else:
                direct_url     = ""
                browse_url_val = BROWSE_URL_FMT.format(tur=row_tur, tertip=tertip, no=no)

            docs.append({
                "doc_id":         doc_id,
                "mevzuat_no":     no,
                "mevzuat_tertip": tertip,
                "mevzuat_adi":    adi,
                "tur_kodu":       row_tur,
                "rg_tarihi":      parse_date_dmY(str(row.get("resmiGazeteTarihi", ""))),
                "rg_sayisi":      str(row.get("resmiGazeteSayisi", "")).strip(),
                "kabul_tarihi":   parse_date_dmY(str(row.get("kabulTarih", ""))),
                "pdf_url":        PDF_URL_FMT.format(tur=row_tur, tertip=tertip, no=no),
                "direct_url":     direct_url,
                "browse_url":     browse_url_val,
            })

            if limit is not None and len(docs) >= limit:
                return docs

        start += len(batch)
        draw  += 1

        if start % 1000 == 0 or start >= (total or 0):
            logger.info(f"  [GENEL] {start}/{total} listelendi...")

        if start >= (total or 0):
            break

    return docs


# ─── İndirme Fonksiyonu ───────────────────────────────────────────────────────

async def download_doc(
    session:       aiohttp.ClientSession,
    doc:           dict,
    out_dir:       Path,
    hash_registry: HashRegistry,
    tur_slug:      str,
    sem:           asyncio.Semaphore,
    stats_lock:    asyncio.Lock,
    stats:         dict,
    dry_run:       bool = False,
) -> dict:
    """
    Tek dokümanı indir (async).

    İndirme zinciri:
      1. PDF_URL_FMT  → validate_pdf
      2. DOC_URL_FMT  → validate_doc
      3. direct_url   → tam URL (tur 22 CB Genelgesi vb.)
      4. browse_url   → BeautifulSoup parse → MevzuatMetin linkleri
      5. browse_url   → BeautifulSoup parse → GeneratePdf linkleri
      6. browse_url HTML fallback → validate_html_document
    """
    doc_id = doc["doc_id"]
    no     = doc["mevzuat_no"]
    tertip = doc["mevzuat_tertip"]
    tur    = doc["tur_kodu"]

    if dry_run:
        return {"doc_id": doc_id, "status": "dry_run", "format": "-", "bytes": 0}

    file_stem = f"{tur}_{tertip}_{no}"
    pdf_path  = out_dir / f"{file_stem}.pdf"
    doc_path  = out_dir / f"{file_stem}.doc"
    txt_path  = out_dir / f"{tur}_{tertip}_{no}.txt"
    meta_path = metadata_json_path(out_dir, f"{tur}_{tertip}_{no}")
    existing_path: Path | None = None
    for suffix in (".pdf", ".doc", ".docx", ".json", ".html", ".bin", ".txt"):
        existing = out_dir / f"{file_stem}{suffix}"
        if existing.exists() and existing.stat().st_size > 0:
            existing_path = existing
            break
    known_hash = await hash_registry.get_known_hash(doc_id)

    fmt:         str | None   = None
    out_path:    Path | None  = None
    part:        Path | None  = None
    total_bytes: int          = 0
    digest:      str | None   = None
    last_status: int | None   = None
    last_bytes:  bytes | None = None

    async with sem:
        # 1️⃣ PDF_URL_FMT
        pdf_url = doc["pdf_url"]
        part    = Path(str(pdf_path) + ".part")
        result  = await stream_download(session, pdf_url, part, check_pdf=True)
        if result is not None:
            total_bytes, digest, detected_ext, _content_type = result
            fmt      = detected_ext.lstrip(".")
            out_path = out_dir / f"{file_stem}{detected_ext}"
            if part != Path(str(out_path) + ".part"):
                part.unlink(missing_ok=True)
                part = Path(str(out_path) + ".part")
                # re-download into the correct extension path
                result = await stream_download(session, pdf_url, part, check_pdf=True)
                if result is None:
                    part = None
                else:
                    total_bytes, digest, detected_ext, _content_type = result
                    fmt = detected_ext.lstrip(".")
                    out_path = out_dir / f"{file_stem}{detected_ext}"
        else:
            part.unlink(missing_ok=True)
            part = None

        # 2️⃣ DOC_URL_FMT
        if out_path is None:
            doc_url = DOC_URL_FMT.format(tur=tur, tertip=tertip, no=no)
            part    = Path(str(doc_path) + ".part")
            result  = await stream_download(session, doc_url, part,
                                            check_pdf=False, validate_fn=validate_doc)
            if result is not None:
                total_bytes, digest, detected_ext, _content_type = result
                fmt      = detected_ext.lstrip(".")
                out_path = out_dir / f"{file_stem}{detected_ext}"
                if part != Path(str(out_path) + ".part"):
                    part.unlink(missing_ok=True)
                    part = Path(str(out_path) + ".part")
                    result = await stream_download(session, doc_url, part, check_pdf=False, validate_fn=validate_doc)
                    if result is None:
                        part = None
                    else:
                        total_bytes, digest, detected_ext, _content_type = result
                        fmt = detected_ext.lstrip(".")
                        out_path = out_dir / f"{file_stem}{detected_ext}"
            else:
                part.unlink(missing_ok=True)
                part = None

        # 3️⃣ direct_url (tur 22 CB Genelgesi vb.)
        if out_path is None and doc.get("direct_url"):
            d_url   = doc["direct_url"]
            d_ext_m = _DIRECT_EXT_RE.search(d_url)
            d_ext   = d_ext_m.group(1).lower() if d_ext_m else "pdf"
            d_path  = out_dir / f"{file_stem}.{d_ext}"
            part    = Path(str(d_path) + ".part")
            result  = await stream_download(
                session, d_url, part,
                check_pdf=(d_ext == "pdf"),
                validate_fn=None if d_ext == "pdf" else validate_doc,
            )
            if result is not None:
                total_bytes, digest, detected_ext, _content_type = result
                fmt      = detected_ext.lstrip(".")
                out_path = out_dir / f"{file_stem}{detected_ext}"
                if part != Path(str(out_path) + ".part"):
                    part.unlink(missing_ok=True)
                    part = Path(str(out_path) + ".part")
                    result = await stream_download(
                        session, d_url, part,
                        check_pdf=(d_ext == "pdf"),
                        validate_fn=None if d_ext == "pdf" else validate_doc,
                    )
                    if result is None:
                        part = None
                    else:
                        total_bytes, digest, detected_ext, _content_type = result
                        fmt = detected_ext.lstrip(".")
                        out_path = out_dir / f"{file_stem}{detected_ext}"
            else:
                part.unlink(missing_ok=True)
                part = None

        # 4️⃣ & 5️⃣ Browse sayfası → MevzuatMetin linkleri + GeneratePdf
        if out_path is None:
            browse_url = doc.get("browse_url", "")
            for bl_url, bl_ext in await fetch_browse_links(session, browse_url):
                bl_path = pdf_path if bl_ext == "pdf" else doc_path
                bl_part = Path(str(bl_path) + ".part")
                result  = await stream_download(
                    session, bl_url, bl_part,
                    check_pdf=(bl_ext == "pdf"),
                    validate_fn=None if bl_ext == "pdf" else validate_doc,
                )
                if result is not None:
                    total_bytes, digest, detected_ext, _content_type = result
                    fmt      = detected_ext.lstrip(".")
                    out_path = out_dir / f"{file_stem}{detected_ext}"
                    if bl_part != Path(str(out_path) + ".part"):
                        bl_part.unlink(missing_ok=True)
                        bl_part = Path(str(out_path) + ".part")
                        result = await stream_download(
                            session, bl_url, bl_part,
                            check_pdf=(bl_ext == "pdf"),
                            validate_fn=None if bl_ext == "pdf" else validate_doc,
                        )
                        if result is None:
                            continue
                        total_bytes, digest, detected_ext, _content_type = result
                        fmt = detected_ext.lstrip(".")
                        out_path = out_dir / f"{file_stem}{detected_ext}"
                    part = bl_part
                    break
                bl_part.unlink(missing_ok=True)

        # 6️⃣ HTML fallback → TXT (HTML kaydedilmez, düz metin çıkarılır)
        if out_path is None and doc.get("browse_url"):
            s, html_bytes = await fetch_with_retry(session, doc["browse_url"])
            last_status = s
            if s == 200 and html_bytes:
                last_bytes = html_bytes[:512]
                if validate_html_document(html_bytes):
                    part = Path(str(txt_path) + ".part")
                    try:
                        metin = extract_text_from_html(html_bytes)
                        if not metin.strip():
                            part = None
                        else:
                            part.parent.mkdir(parents=True, exist_ok=True)
                            async with aiofiles.open(part, "w", encoding="utf-8") as fh:
                                await fh.write(metin)
                            total_bytes = len(metin.encode("utf-8"))
                            digest      = hashlib.sha256(metin.encode("utf-8")).hexdigest()
                            fmt         = "txt"
                            out_path    = txt_path
                    except Exception:
                        if part:
                            part.unlink(missing_ok=True)
                        part = None

    if out_path is None:
        fail_status = classify_fetch_failure(last_status, last_bytes)
        logger.warning(f"  {fail_status}: {doc_id}")
        async with stats_lock:
            stats[fail_status] = stats.get(fail_status, 0) + 1
        return {"doc_id": doc_id, "status": fail_status, "format": "-", "bytes": 0}

    if known_hash and digest == known_hash and existing_path is not None:
        if part is not None:
            part.unlink(missing_ok=True)
        async with stats_lock:
            stats["skip"] = stats.get("skip", 0) + 1
        return {
            "doc_id": doc_id,
            "status": "skip",
            "format": existing_path.suffix[1:],
            "path": str(existing_path),
            "bytes": existing_path.stat().st_size,
        }

    was_update = existing_path is not None and known_hash is not None and digest != known_hash

    # Duplicate kontrolü — rename öncesi
    orig_path = await hash_registry.check_part_and_register(part, out_path, doc_id, tur_slug, digest)
    if orig_path:
        logger.debug(f"  Duplicate: {doc_id} → {orig_path}")
        part.unlink(missing_ok=True)
        # Duplicate meta
        _meta_dup = _build_meta(doc, tur_slug, fmt, total_bytes, orig_path)
        await _write_meta(meta_path, _meta_dup)
        async with stats_lock:
            stats["duplicate"] = stats.get("duplicate", 0) + 1
        return {"doc_id": doc_id, "status": "duplicate", "format": fmt, "bytes": 0}

    # Atomik rename
    try:
        if existing_path and existing_path != out_path and existing_path.exists():
            existing_path.unlink(missing_ok=True)
        await asyncio.to_thread(part.replace, out_path)
    except Exception as e:
        logger.warning(f"  Rename hatası {doc_id}: {e}")
        part.unlink(missing_ok=True)
        await hash_registry.deregister(doc_id, digest)
        async with stats_lock:
            stats["write_error"] = stats.get("write_error", 0) + 1
        return {"doc_id": doc_id, "status": "write_error", "format": fmt, "bytes": 0}

    # Meta JSON
    meta = _build_meta(doc, tur_slug, fmt, total_bytes)
    await _write_meta(meta_path, meta)

    final_status = "updated" if was_update else "ok"
    async with stats_lock:
        stats[final_status] = stats.get(final_status, 0) + 1
        stats["byte"] = stats.get("byte", 0) + total_bytes

    return {"doc_id": doc_id, "status": final_status, "format": fmt,
            "path": str(out_path), "bytes": total_bytes}


def _build_meta(doc: dict, tur_slug: str, fmt: str | None,
                total_bytes: int, duplicate_of: str | None = None) -> dict:
    tur = doc["tur_kodu"]
    m = {
        "doc_id":         doc["doc_id"],
        "tur_kodu":       tur,
        "tur_adi":        tur_adi_for(tur),
        "tur_slug":       tur_slug,
        "mevzuat_no":     doc["mevzuat_no"],
        "mevzuat_tertip": doc["mevzuat_tertip"],
        "mevzuat_adi":    doc["mevzuat_adi"],
        "rg_tarihi":      doc.get("rg_tarihi"),
        "rg_sayisi":      doc.get("rg_sayisi"),
        "kabul_tarihi":   doc.get("kabul_tarihi"),
        "format":         fmt,
        "pdf_url":        doc.get("pdf_url"),
        "boyut_byte":     total_bytes,
        "indirme_tarihi": datetime.now().isoformat(),
    }
    if duplicate_of:
        m["duplicate_of"] = duplicate_of
    return m


async def _write_meta(meta_path: Path, meta: dict):
    meta_part = Path(str(meta_path) + ".part")
    try:
        meta_part.parent.mkdir(parents=True, exist_ok=True)
        async with aiofiles.open(meta_part, "w", encoding="utf-8") as fh:
            await fh.write(json.dumps(meta, ensure_ascii=False, indent=2))
        await asyncio.to_thread(meta_part.replace, meta_path)
    except Exception as e:
        logger.debug(f"  Meta yazma hatası ({meta_path.name}): {e}")
        meta_part.unlink(missing_ok=True)


# ─── Ana İşleyici ─────────────────────────────────────────────────────────────

async def isle_tumu(
    checkpoint:       Checkpoint,
    hash_registry:    HashRegistry,
    removed_registry: RemovedDocsRegistry,
    coverage_report:  CoverageReport,
    dry_run:          bool = False,
    limit:            int | None = None,
    doc_workers:      int  = FILE_CONC,
):
    connector = aiohttp.TCPConnector(limit=doc_workers + 4, ssl=False)
    async with aiohttp.ClientSession(
        connector=connector,
        headers=build_session_headers(),
        timeout=TIMEOUT,
    ) as session:

        # ── Listeleme ──────────────────────────────────────────────────────────
        logger.info("[GENEL] Tüm mevzuat listesi çekiliyor (MevzuatTur=0, GenelArama=True)...")
        fresh_docs = await fetch_all_doc_list(session, limit=limit)

        if not fresh_docs:
            logger.warning("[GENEL] Hiç doküman bulunamadı — indirme iptal.")
            return

        logger.info(f"[GENEL] {len(fresh_docs)} doküman listelendi, türlere göre gruplandırılıyor...")
        terminal.info("listeleme tamamlandi", listelenen=len(fresh_docs), tur_sayisi=len(set(doc["tur_kodu"] for doc in fresh_docs)))

        # ── Türlere göre gruplama ──────────────────────────────────────────────
        tur_gruplari: dict[int, list[dict]] = {}
        for doc in fresh_docs:
            tur_gruplari.setdefault(doc["tur_kodu"], []).append(doc)

        logger.info(f"[GENEL] {len(tur_gruplari)} farklı tür kodu tespit edildi:")
        for kodu, grup in sorted(tur_gruplari.items()):
            logger.info(f"  [{kodu:2d}] {tur_adi_for(kodu):<45} {len(grup):5d} dok → {tur_slug_for(kodu)}/")

        # ── Her tür için dizin + manifest ──────────────────────────────────────
        tur_doc_map: dict[int, list[dict]] = {}

        for tur_kodu, grup_docs in sorted(tur_gruplari.items()):
            slug     = tur_slug_for(tur_kodu)
            adi      = tur_adi_for(tur_kodu)
            tur_dir  = DATA_DIR / slug
            tur_dir.mkdir(parents=True, exist_ok=True)

            manifest_path = tur_dir / "manifest.json"
            old_docs      = None
            if manifest_path.exists():
                try:
                    cached   = json.loads(manifest_path.read_text("utf-8"))
                    old_docs = cached.get("docs", [])
                    logger.info(f"  [{tur_kodu:2d}] {adi} — eski manifest: {len(old_docs)} dok")
                except Exception:
                    old_docs = None

            old_ids   = {d["doc_id"] for d in (old_docs or [])}
            fresh_ids = {d["doc_id"] for d in grup_docs}
            fresh_map = {d["doc_id"]: d for d in grup_docs}

            for sid in (old_ids - fresh_ids):
                d = {d["doc_id"]: d for d in (old_docs or [])}.get(sid, {})
                await removed_registry.record_removed(sid, slug, adi, d.get("mevzuat_adi", ""))
                logger.info(f"  ⚠ Manifeste artık yok: {sid} ({adi})")

            for gid in fresh_ids & {did for did, st in removed_registry.state.items() if st == "removed"}:
                d = fresh_map.get(gid, {})
                await removed_registry.record_restored(gid, slug, adi, d.get("mevzuat_adi", ""))
                logger.info(f"  ✓ Daha önce silinen döndü: {gid} ({adi})")

            if not dry_run:
                manifest_data = {
                    "tur_kodu": tur_kodu, "tur_adi": adi, "tur_slug": slug,
                    "docs": grup_docs, "cekme_tarihi": datetime.now().isoformat(),
                }
                manifest_tmp = Path(str(manifest_path) + ".tmp")
                manifest_tmp.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), "utf-8")
                manifest_tmp.replace(manifest_path)

            tur_doc_map[tur_kodu] = grup_docs

        # ── Paralel indirme ────────────────────────────────────────────────────
        _STATUS_KEYS = ["ok", "updated", "skip", "duplicate", "no_file", "request_failed",
                        "maintenance", "html_error", "blocked", "invalid_response",
                        "failed", "write_error"]

        toplam_stats: dict[str, int] = {k: 0 for k in _STATUS_KEYS}
        toplam_stats["byte"] = 0
        tur_sayaclar: dict[int, dict] = {
            kodu: {"listed": len(docs), **{k: 0 for k in _STATUS_KEYS}, "byte": 0}
            for kodu, docs in tur_doc_map.items()
        }

        tum_docs = []
        for tur_kodu, grup_docs in tur_doc_map.items():
            slug    = tur_slug_for(tur_kodu)
            out_dir = DATA_DIR / slug
            for doc in grup_docs:
                tum_docs.append((doc, out_dir, slug, tur_kodu))

        toplam     = len(tum_docs)
        sem        = asyncio.Semaphore(doc_workers)
        stats_lock = asyncio.Lock()
        done_count = 0
        flush_count = 0

        logger.info(f"[GENEL] {toplam} doküman indiriliyor ({doc_workers} eş zamanlı)...")

        async def _indir(gorev):
            nonlocal done_count, flush_count
            doc, out_dir, slug, tur_kodu = gorev
            try:
                sonuc = await download_doc(
                    session, doc, out_dir, hash_registry,
                    slug, sem, stats_lock, toplam_stats, dry_run,
                )
            except Exception as e:
                logger.error(f"  İç hata {doc.get('doc_id', '?')}: {e}")
                sonuc = {"doc_id": doc.get("doc_id", "?"), "status": "failed",
                         "format": "?", "bytes": 0}

            status = sonuc.get("status", "failed")
            async with stats_lock:
                if status not in toplam_stats:
                    toplam_stats["failed"] = toplam_stats.get("failed", 0) + 1
                tc = tur_sayaclar[tur_kodu]
                if status in tc:
                    tc[status] += 1
                else:
                    tc["failed"] += 1
                tc["byte"] += sonuc.get("bytes", 0)

                done_count  += 1
                flush_count += 1
                cur_done = done_count

            if cur_done % 100 == 0:
                async with stats_lock:
                    ok_n   = toplam_stats.get("ok", 0)
                    upd_n  = toplam_stats.get("updated", 0)
                    skip_n = toplam_stats.get("skip", 0)
                    dup_n  = toplam_stats.get("duplicate", 0)
                    nf_n   = toplam_stats.get("no_file", 0)
                    err_n  = toplam_stats.get("failed", 0) + toplam_stats.get("write_error", 0)
                logger.info(
                    f"  [{cur_done}/{toplam}] ok:{ok_n} upd:{upd_n} skip:{skip_n} "
                    f"dup:{dup_n} yok:{nf_n} err:{err_n}"
                )
                terminal.progress(
                    "belgeler",
                    current=cur_done,
                    total=toplam,
                    ok=ok_n,
                    updated=upd_n,
                    skip=skip_n,
                    duplicate=dup_n,
                    no_file=nf_n,
                    error=err_n,
                )

            if flush_count >= FLUSH_EVERY:
                async with stats_lock:
                    flush_count = 0
                await hash_registry.flush()

        await asyncio.gather(*[_indir(g) for g in tum_docs])

        # ── Son flush + checkpoint ─────────────────────────────────────────────
        await hash_registry.flush()

        tur_stats = {}
        for tur_kodu, tc in tur_sayaclar.items():
            slug = tur_slug_for(tur_kodu)
            tur_stats[slug] = {
                "tur_kodu":         tur_kodu,
                "listed":           tc["listed"],
                "ok":               tc.get("ok", 0),
                "updated":          tc.get("updated", 0),
                "skip":             tc.get("skip", 0),
                "duplicate":        tc.get("duplicate", 0),
                "no_file":          tc.get("no_file", 0),
                "request_failed":   tc.get("request_failed", 0),
                "maintenance":      tc.get("maintenance", 0),
                "html_error":       tc.get("html_error", 0),
                "blocked":          tc.get("blocked", 0),
                "invalid_response": tc.get("invalid_response", 0),
                "failed":           tc.get("failed", 0) + tc.get("write_error", 0),
                "byte":             tc.get("byte", 0),
            }

        await checkpoint.guncelle(
            listed_count = len(fresh_docs),
            tur_stats    = tur_stats,
            toplam_byte  = toplam_stats.get("byte", 0),
            tamamlandi   = True,
        )

        coverage_rows = []
        total_expected = 0
        total_processed = 0
        for tur_kodu, tc in sorted(tur_sayaclar.items()):
            expected = tc["listed"]
            processed = (
                tc.get("ok", 0)
                + tc.get("updated", 0)
                + tc.get("skip", 0)
                + tc.get("duplicate", 0)
                + tc.get("no_file", 0)
                + tc.get("request_failed", 0)
                + tc.get("maintenance", 0)
                + tc.get("html_error", 0)
                + tc.get("blocked", 0)
                + tc.get("invalid_response", 0)
                + tc.get("failed", 0)
                + tc.get("write_error", 0)
            )
            coverage_rows.append({
                "tur_kodu": tur_kodu,
                "tur_adi": tur_adi_for(tur_kodu),
                "tur_slug": tur_slug_for(tur_kodu),
                "expected_count": expected,
                "processed_count": processed,
                "ok": tc.get("ok", 0),
                "updated": tc.get("updated", 0),
                "skip": tc.get("skip", 0),
                "duplicate": tc.get("duplicate", 0),
                "no_file": tc.get("no_file", 0),
                "request_failed": tc.get("request_failed", 0),
                "maintenance": tc.get("maintenance", 0),
                "html_error": tc.get("html_error", 0),
                "blocked": tc.get("blocked", 0),
                "invalid_response": tc.get("invalid_response", 0),
                "failed": tc.get("failed", 0) + tc.get("write_error", 0),
                "write_error": tc.get("write_error", 0),
                "coverage_status": "tam" if processed == expected else ("eksik" if processed < expected else "fazla"),
            })
            total_expected += expected
            total_processed += processed

        await coverage_report.finalize(
            per_type=coverage_rows,
            summary={
                "listed_count": len(fresh_docs),
                "expected_count": total_expected,
                "processed_count": total_processed,
                "ok": toplam_stats.get("ok", 0),
                "updated": toplam_stats.get("updated", 0),
                "skip": toplam_stats.get("skip", 0),
                "duplicate": toplam_stats.get("duplicate", 0),
                "no_file": toplam_stats.get("no_file", 0),
                "request_failed": toplam_stats.get("request_failed", 0),
                "maintenance": toplam_stats.get("maintenance", 0),
                "html_error": toplam_stats.get("html_error", 0),
                "blocked": toplam_stats.get("blocked", 0),
                "invalid_response": toplam_stats.get("invalid_response", 0),
                "failed": toplam_stats.get("failed", 0) + toplam_stats.get("write_error", 0),
                "coverage_tam": sum(1 for row in coverage_rows if row["coverage_status"] == "tam"),
                "coverage_eksik": sum(1 for row in coverage_rows if row["coverage_status"] == "eksik"),
                "coverage_fazla": sum(1 for row in coverage_rows if row["coverage_status"] == "fazla"),
            },
        )

        mb = round(toplam_stats.get("byte", 0) / 1024 / 1024, 1)
        logger.info("")
        logger.info("=" * 65)
        terminal.summary(
        "calistirma tamamlandi",
        listelenen=toplam,
        ok=toplam_stats.get("ok", 0),
        updated=toplam_stats.get("updated", 0),
        skip=toplam_stats.get("skip", 0),
        duplicate=toplam_stats.get("duplicate", 0),
        failed=toplam_stats.get("failed", 0) + toplam_stats.get("write_error", 0),
        boyut_mb=mb,
    )
        logger.info("  INDIRME TAMAMLANDI")
        logger.info(f"  Toplam listelenen : {toplam:,}")
        logger.info(f"  Coverage          : processed {total_processed:,} / expected {total_expected:,}")
        logger.info(f"  Coverage raporu   : {COVERAGE_REPORT_FILE}")
        logger.info(f"  İndirilen (ok)    : {toplam_stats.get('ok', 0):,}")
        logger.info(f"  Güncellenen       : {toplam_stats.get('updated', 0):,}")
        logger.info(f"  Atlanan (skip)    : {toplam_stats.get('skip', 0):,}")
        logger.info(f"  Duplicate         : {toplam_stats.get('duplicate', 0):,}")
        logger.info(f"  Dosya yok         : {toplam_stats.get('no_file', 0):,}")
        logger.info(f"  Ağ/timeout        : {toplam_stats.get('request_failed', 0):,}")
        logger.info(f"  Bakım             : {toplam_stats.get('maintenance', 0):,}")
        logger.info(f"  HTML hata         : {toplam_stats.get('html_error', 0):,}")
        logger.info(f"  Engellendi        : {toplam_stats.get('blocked', 0):,}")
        logger.info(f"  Geçersiz yanıt    : {toplam_stats.get('invalid_response', 0):,}")
        logger.info(f"  Toplam boyut      : {mb:.1f} MB")
        logger.info(f"  Başarısız         : {toplam_stats.get('failed', 0) + toplam_stats.get('write_error', 0):,}")
        if removed_registry.removed_count:
            logger.info(f"  Silinen dok.      : {removed_registry.removed_count} (arşivde)")
        if removed_registry.restored_count:
            logger.info(f"  Geri dönen        : {removed_registry.restored_count}")
        logger.info(f"  {'─' * 43}")

        for tur_kodu, tc in sorted(tur_sayaclar.items()):
            adi   = tur_adi_for(tur_kodu)
            slug  = tur_slug_for(tur_kodu)
            nf_s  = f" yok:{tc.get('no_file', 0)}" if tc.get("no_file") else ""
            dup_s = f" dup:{tc.get('duplicate', 0)}" if tc.get("duplicate") else ""
            upd_s = f" upd:{tc.get('updated', 0):5d}" if tc.get("updated") else " upd:    0"
            logger.info(
                f"  [{tur_kodu:2d}] {adi:<40} "
                f"ok:{tc.get('ok', 0):5d}{upd_s} skip:{tc.get('skip', 0):5d}{dup_s}{nf_s}  → {slug}/"
            )
        logger.info("=" * 65)


# ─── Ana Akış ─────────────────────────────────────────────────────────────────

def main():
    run_started_at = datetime.now()
    parser = argparse.ArgumentParser(description="Specter.ai — mevzuat.gov.tr Async Downloader v2")
    parser.add_argument("--dry-run",     action="store_true",
                        help="İndirmeden listele")
    parser.add_argument("--limit", type=int, default=None, help="Listeleme/indirme icin belge limiti")
    parser.add_argument("--reset",       action="store_true",
                        help="Checkpoint sıfırla")
    args = parser.parse_known_args()[0]

    setup_logging()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REMOVED_DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)

    if args.reset and CHECKPOINT_FILE.exists():
        CHECKPOINT_FILE.unlink()
        logger.info("Checkpoint sıfırlandı.")

    checkpoint       = Checkpoint(CHECKPOINT_FILE)
    hash_registry    = HashRegistry(HASH_REGISTRY_FILE)
    removed_registry = RemovedDocsRegistry(REMOVED_DOCS_FILE)
    coverage_report  = CoverageReport(COVERAGE_REPORT_FILE)

    logger.info("=" * 65)
    logger.info("  Specter.ai — mevzuat.gov.tr Async Downloader v2")
    logger.info("  Sorgu modu  : MevzuatTur=0, GenelArama=True")
    logger.info(f"  Semaphore   : {FILE_CONC} eş zamanlı indirme")
    logger.info(f"  Çıktı dizini: {DATA_DIR.resolve()}")
    logger.info(f"  Dry-run     : {args.dry_run}")
    logger.info("=" * 65)
    terminal.info("calistirma basladi", semaphore=FILE_CONC, dry_run=args.dry_run)

    if args.dry_run:
        async def _dry():
            connector = aiohttp.TCPConnector(ssl=False)
            async with aiohttp.ClientSession(
                connector=connector,
                headers=build_session_headers(),
                timeout=TIMEOUT,
            ) as session:
                docs = await fetch_all_doc_list(session, limit=args.limit)
                logger.info(f"\nToplam {len(docs)} doküman listelendi")
                tur_sayim: dict[int, int] = {}
                for d in docs:
                    tur_sayim[d["tur_kodu"]] = tur_sayim.get(d["tur_kodu"], 0) + 1
                for kodu, sayi in sorted(tur_sayim.items()):
                    logger.info(f"  [{kodu:2d}] {tur_adi_for(kodu):<45} {sayi:5d} dok")
                logger.info("\nİlk 5 doküman:")
                for d in docs[:5]:
                    logger.info(f"  {d['doc_id']} — {d['mevzuat_adi'][:70]} | RG: {d['rg_tarihi']}")
                return docs, tur_sayim
        docs, tur_sayim = asyncio.run(_dry())
        run_finished_at = datetime.now()
        type_manifests = [
            {
                "unit_key": tur_slug_for(kodu),
                "unit_label": tur_adi_for(kodu),
                "document_count": sayi,
            }
            for kodu, sayi in sorted(tur_sayim.items())
        ]
        write_json_artifact(
            DATA_DIR,
            "coverage_report.json",
            payload={
                "generated_at": run_finished_at.isoformat(),
                "summary": {
                    "unit_count": len(type_manifests),
                    "expected_total": len(docs),
                    "parsed_total": len(docs),
                    "ok_total": 0,
                    "skip_total": 0,
                    "duplicate_total": 0,
                    "fail_total": 0,
                    "dry_run_total": len(docs),
                },
                "items": type_manifests,
            },
        )
        ensure_jsonl_artifact(DATA_DIR, "errors.jsonl")
        ensure_jsonl_artifact(DATA_DIR, "removed_docs.jsonl")
        write_json_artifact(
            DATA_DIR,
            "manifest.json",
            payload=build_manifest_index(
                source="mevzuatgov",
                manifest_scope="dry_run",
                unit_type="type",
                manifests=type_manifests,
                generated_at=run_finished_at.isoformat(),
            ),
        )
        write_run_summary(
            DATA_DIR,
            {
                "source": "mevzuatgov",
                "run_started_at": run_started_at.isoformat(),
                "run_finished_at": run_finished_at.isoformat(),
                "status": "success",
                "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
                "mode": {"dry_run": True, "limit": args.limit},
                "scope": {
                    "unit_type": "type",
                    "units_total": len(type_manifests),
                    "units_processed": len(type_manifests),
                    "units_failed": 0,
                },
                "documents": {
                    "expected_total": len(docs),
                    "discovered_total": len(docs),
                    "downloaded_ok": 0,
                    "skipped": 0,
                    "duplicates": 0,
                    "failed": 0,
                    "bytes_written": 0,
                },
                "coverage": {"status_counts": {"tam": 0, "eksik": 0, "fazla": 0, "bos_parse": 0, "hata": 0}},
                "artifacts": {
                    "coverage_report": "coverage_report.json",
                    "errors": "errors.jsonl",
                    "removed_docs": "removed_docs.jsonl",
                    "manifest_scope": "dry_run",
                },
            },
        )
        return

    asyncio.run(isle_tumu(
        checkpoint, hash_registry, removed_registry, coverage_report,
        dry_run=args.dry_run,
        limit=args.limit,
        doc_workers=FILE_CONC,
    ))

    manifest_entries = []
    for manifest_path in sorted(DATA_DIR.glob("*/manifest.json")):
        try:
            payload = json.loads(manifest_path.read_text("utf-8"))
        except Exception:
            continue
        docs = payload.get("documents", payload.get("docs", []))
        manifest_entries.append(
            {
                "unit_key": payload.get("unit_key", payload.get("tur_slug", manifest_path.parent.name)),
                "unit_label": payload.get("unit_label", payload.get("tur_adi", manifest_path.parent.name)),
                "path": str(manifest_path.relative_to(DATA_DIR)).replace("\\", "/"),
                "document_count": len(docs),
            }
        )

    run_finished_at = datetime.now()
    coverage_payload = json.loads(COVERAGE_REPORT_FILE.read_text("utf-8")) if COVERAGE_REPORT_FILE.exists() else {}
    summary = coverage_payload.get("summary", {})
    write_json_artifact(DATA_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(DATA_DIR, "errors.jsonl")
    ensure_jsonl_artifact(DATA_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        DATA_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="mevzuatgov",
            manifest_scope="per_source_unit",
            unit_type="type",
            manifests=manifest_entries,
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        DATA_DIR,
        {
            "source": "mevzuatgov",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"dry_run": args.dry_run, "limit": args.limit},
            "scope": {
                "unit_type": "type",
                "units_total": len(manifest_entries),
                "units_processed": len(manifest_entries),
                "units_failed": 0,
            },
            "documents": {
                "expected_total": int(summary.get("expected_count", 0)),
                "discovered_total": int(summary.get("processed_count", 0)),
                "downloaded_ok": int(summary.get("ok", 0)),
                "skipped": int(summary.get("skip", 0)),
                "duplicates": int(summary.get("duplicate", 0)),
                "failed": int(summary.get("failed", 0)),
                "bytes_written": int(checkpoint.data.get("toplam_byte", 0)),
            },
            "coverage": {
                "status_counts": {
                    "tam": int(summary.get("coverage_tam", 0)),
                    "eksik": int(summary.get("coverage_eksik", 0)),
                    "fazla": int(summary.get("coverage_fazla", 0)),
                    "bos_parse": 0,
                    "hata": 0,
                }
            },
            "artifacts": {
                "coverage_report": "coverage_report.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "per_source_unit",
            },
        },
    )


if __name__ == "__main__":
    main()
