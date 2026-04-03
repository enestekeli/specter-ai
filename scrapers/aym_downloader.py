#!/usr/bin/env python3
"""
aym_downloader.py — AYM Norm Denetimi Kararları İndirici
Kaynak: normkararlarbilgibankasi.anayasa.gov.tr
Çıktı:  data/raw/aym_norm_kararlar/
          meta_{year}_{no}.json   — her karar için metadata
          K.{year}-{no}.nrm.pdf  — karar tam metni (PDF)

Kullanım:
  python aym_downloader.py                  # tümünü indir
  python aym_downloader.py --workers 3
  python aym_downloader.py --limit 100      # test: sadece 100 karar
  python aym_downloader.py --reset          # checkpoint'i sıfırla

Meta yapısı (Neo4j için kritik):
  normlar[]: kanun_no, kanun_adi, madde_no, sonuc (İptal/Ret), anayasa_maddeleri
  → IPTAL_ETTI ilişkisi için doğrudan girdi
"""

import re
import sys
import json
import time
import math
import random
import hashlib
import logging
import argparse
import threading
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from logging.handlers import RotatingFileHandler

import requests
from bs4 import BeautifulSoup

# ── Sabitler ─────────────────────────────────────────────────────────────────
BASE_URL    = "https://normkararlarbilgibankasi.anayasa.gov.tr"
LIST_URL    = BASE_URL + "/?page={page}"
DETAIL_URL  = BASE_URL + "/ND/{year}/{no}"
PDF_URL_PATTERNS = [
    BASE_URL + "/Dosyalar/Kararlar/KararPDF/{year}-{no}-nrm.pdf",
    BASE_URL + "/Dosyalar/Kararlar/KararPDF/K.{year}-{no}.nrm.pdf",
]

OUT_DIR           = Path("data/raw/aym_norm_kararlar")
CHECKPOINT_FILE   = Path("data/registry/.checkpoint_aym.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_aym.json")
LOG_FILE          = Path("logs/scrapers/aym_norm_kararlar.log")
MISSING_REPORT_FILE = Path("logs/scrapers/missing_kararlar.json")

DEFAULT_PAGE_SIZE = 10
MAX_WORKERS  = int(os.getenv("AYM_MAX_WORKERS", "10"))
LIST_REQ_DELAY = float(os.getenv("AYM_LIST_REQ_DELAY", "0.8"))
DETAIL_REQ_DELAY = float(os.getenv("AYM_DETAIL_REQ_DELAY", "0.8"))
PDF_REQ_DELAY = float(os.getenv("AYM_PDF_REQ_DELAY", "0.8"))
RETRY_DELAY  = float(os.getenv("AYM_RETRY_DELAY", "5.0"))
MAX_RETRIES  = int(os.getenv("AYM_MAX_RETRIES", "3"))
CHECKPOINT_SAVE_EVERY = int(os.getenv("AYM_CHECKPOINT_SAVE_EVERY", "25"))
HASH_SAVE_EVERY = int(os.getenv("AYM_HASH_SAVE_EVERY", "25"))
JITTER_RATIO = float(os.getenv("AYM_JITTER_RATIO", "0.25"))
LOG_MAX_BYTES = int(os.getenv("AYM_LOG_MAX_BYTES", str(5 * 1024 * 1024)))
LOG_BACKUP_COUNT = int(os.getenv("AYM_LOG_BACKUP_COUNT", "5"))

_thread_local = threading.local()

# ── Logging ──────────────────────────────────────────────────────────────────
LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
_stream_handler = logging.StreamHandler(sys.stdout)
_stream_handler.stream = open(sys.stdout.fileno(), mode='w', encoding='utf-8', buffering=1, closefd=False)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        RotatingFileHandler(
            LOG_FILE,
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8",
        ),
        _stream_handler,
    ],
)
log = logging.getLogger(__name__)

# ── Hash Registry ────────────────────────────────────────────────────────────
class HashRegistry:
    """PDF içerik hash'lerini takip eder.

    İki amaç:
      1. Duplicate tespiti  : farklı karar_id, aynı PDF
      2. Değişiklik tespiti : aynı karar_id, farklı içerik (sunucu güncellemesi)

    Format geçmişi:
      v1 — düz dict {md5_hex: meta}                   (eski, otomatik migrate)
      v2 — {"by_hash": ..., "by_karar_id": ...}        (MD5, otomatik migrate)
      v3 — {"version": 3, "algo": "sha256", ...}       (SHA-256, güncel)

    v1/v2 → v3 lazy migration: has_changed() çağrısında MD5 hash (32 char)
    tespit edilince mevcut PDF SHA-256 ile yeniden hashlenir, registry
    güncellenir, dosya tekrar indirilmez.
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data: dict = {}      # hash     → meta
        self.id_index: dict = {}  # karar_id → hash
        self._dirty_ops = 0
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if raw.get("version") in (3, 4):
                # v3 format (SHA-256) — direkt yükle
                self.data     = raw.get("by_hash", {})
                self.id_index = raw.get("by_karar_id", {})
            elif "by_hash" in raw:
                # v2 format (MD5) — içerik yükle, lazy migration has_changed()'da
                self.data     = raw.get("by_hash", {})
                self.id_index = raw.get("by_karar_id", {})
            else:
                # v1 format (düz dict MD5) — migrate
                self.data     = raw
                self.id_index = {v["karar_id"]: k for k, v in raw.items() if "karar_id" in v}
        except Exception:
            pass

    def _save(self):
        """Atomik yazım: .tmp dosyasına yaz, sonra replace — crash-safe."""
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(
            json.dumps(
                {"version": 4, "algo": "sha256", "by_hash": self.data, "by_karar_id": self.id_index},
                ensure_ascii=False
            ),
            "utf-8"
        )
        tmp.replace(self.path)
        self._dirty_ops = 0

    def flush(self):
        with self.lock:
            if self._dirty_ops:
                self._save()

    @staticmethod
    def compute(file_path: Path) -> str:
        """SHA-256 hex digest hesapla (64 karakter)."""
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def has_changed(self, file_path: Path, karar_id: str) -> bool:
        """Diskteki PDF daha önce kaydettiğimizden farklı mı?
        True  → içerik değişmiş veya kayıt yok → yeniden indir
        False → aynı içerik → skip

        v2→v3 lazy migration:
        Kayıtlı hash MD5 (32 char) ise mevcut PDF'i SHA-256 ile
        yeniden hashle, registry'i güncelle, False döndür (re-download yok).
        """
        if karar_id not in self.id_index:
            return True
        known_hash = self.id_index[karar_id]

        # v2→v3 lazy migration: MD5=32 hex, SHA-256=64 hex
        if len(known_hash) == 32:
            new_hash = self.compute(file_path)
            with self.lock:
                old_meta = self.data.pop(known_hash, {"karar_id": karar_id, "path": str(file_path)})
                self.data[new_hash]      = old_meta
                self.id_index[karar_id]  = new_hash
                self._dirty_ops += 1
                if self._dirty_ops >= HASH_SAVE_EVERY:
                    self._save()
            return False  # dosya değişmedi, yalnızca hash algoritması güncellendi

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

    def check_and_register(
        self,
        file_path: Path,
        karar_id: str,
        *,
        etag: str = "",
        last_modified: str = "",
    ) -> str | None:
        """Dosyayı hashle (SHA-256).
        Farklı bir karar_id'nin kopyasıysa o kararın id'sini döndür (duplicate).
        Yoksa kaydet ve None döndür.
        """
        digest = self.compute(file_path)
        with self.lock:
            if digest in self.data and self.data[digest]["karar_id"] != karar_id:
                return self.data[digest]["karar_id"]  # duplicate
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


# ── Checkpoint ────────────────────────────────────────────────────────────────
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

    def is_page_done(self, page: int) -> bool:
        return page in self.page_set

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

# ── HTTP Session ──────────────────────────────────────────────────────────────
def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
        "Referer": BASE_URL,
    })
    return s

def get_thread_session() -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = make_session()
        _thread_local.session = session
    return session

def build_pdf_urls(year: str, no: str) -> list[str]:
    return [pattern.format(year=year, no=no) for pattern in PDF_URL_PATTERNS]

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
    m = re.search(r'["\'](?P<href>/Dosyalar/Kararlar/KararPDF/[^"\']+\.pdf)["\']', html, re.IGNORECASE)
    if m:
        return BASE_URL + m.group("href")
    return ""

def _compute_backoff(attempt: int, retry_after: str | None = None) -> float:
    if retry_after:
        try:
            return max(float(retry_after), 0.0)
        except ValueError:
            pass
    base = RETRY_DELAY * (2 ** (attempt - 1))
    jitter = random.uniform(0, base * JITTER_RATIO)
    return base + jitter

def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    acceptable_statuses: set[int] | None = None,
    **kwargs,
) -> requests.Response:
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
                log.warning(
                    f"Retry {attempt}/{MAX_RETRIES - 1} | HTTP {r.status_code} | "
                    f"{url} | {delay:.1f}s bekleniyor"
                )
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r
        except Exception as e:
            if attempt == MAX_RETRIES:
                raise
            delay = _compute_backoff(attempt)
            log.warning(
                f"Retry {attempt}/{MAX_RETRIES - 1} | İstek hatası | "
                f"{url} | {e} | {delay:.1f}s sonra tekrar"
            )
            time.sleep(delay)

def get_with_retry(session: requests.Session, url: str, **kwargs) -> requests.Response:
    return request_with_retry(session, "GET", url, acceptable_statuses={200}, **kwargs)

# ── Tarih Dönüşümü ───────────────────────────────────────────────────────────
def tr_date_to_iso(date_str: str) -> str:
    """'25/12/2025' → '2025-12-25'"""
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", date_str.strip())
    if m:
        return f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
    return date_str.strip()

# ── Liste Sayfası Parse ───────────────────────────────────────────────────────
def parse_list_page(html: str) -> list[dict]:
    """/?page=N sayfasından karar kayıtlarını çıkar"""
    soup = BeautifulSoup(html, "html.parser")
    kararlar = []
    seen = set()

    for a in soup.find_all("a", href=re.compile(r"/ND/\d+/\d+")):
        href = a.get("href", "")
        m = re.search(r"/ND/(\d+)/(\d+)", href)
        if not m:
            continue
        year, no = m.group(1), m.group(2)
        karar_id = f"{year}_{no}"
        if karar_id in seen:
            continue
        seen.add(karar_id)

        # Link metninde kısa özet var
        text = a.get_text(" ", strip=True)
        # "E.2025/141, K.2025/274 Sayılı Karar İtiraz | Asliye Ceza | Esas - İptal | ..."
        # Esas No'yu link metninden parse etmeye çalış
        esas_m = re.search(r"E\.(\d{4}/\d+)", text)
        karar_turu_m = re.search(r"(Esas - İptal|Esas - Ret|İlk - Ret|Birleştirme|Esas - Diğer)", text)

        kararlar.append({
            "year":       year,
            "no":         no,
            "karar_id":   karar_id,
            "esas_no":    esas_m.group(1) if esas_m else "",
            "karar_turu": karar_turu_m.group(1) if karar_turu_m else "",
            "url":        BASE_URL + href if href.startswith("/") else href,
            "ozet":       text[:200],
        })

    return kararlar

def extract_total_results(html: str) -> int | None:
    """Liste sayfasındaki '5524 Karar Bulundu' bilgisini çıkar."""
    m = re.search(r"(\d[\d.]*)\s+Karar\s+Bulundu", html, flags=re.IGNORECASE)
    if not m:
        return None
    return int(m.group(1).replace(".", ""))

def get_total_pages(session: requests.Session) -> tuple[int, int, int]:
    """İlk sayfadan toplam karar ve sayfa sayısını bul.

    Pagination HTML'i her zaman son sayfayı göstermeyebildiği için asıl kaynak
    toplam karar adedidir. Sayfa linkleri yalnızca fallback/sanity check olarak
    kullanılır.
    """
    r = get_with_retry(session, LIST_URL.format(page=1))
    soup = BeautifulSoup(r.text, "html.parser")
    count_text = soup.get_text(" ", strip=True)
    first_page_count = len(parse_list_page(r.text)) or DEFAULT_PAGE_SIZE

    pagination_last = 1
    for a in soup.find_all("a", href=re.compile(r"[?&]page=\d+")):
        m2 = re.search(r"page=(\d+)", a.get("href", ""))
        if m2:
            pagination_last = max(pagination_last, int(m2.group(1)))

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
    """Liste sayfasını indir ve beklenmedik boş parse durumlarını yeniden dene."""
    url = LIST_URL.format(page=page)
    r = get_with_retry(session, url)
    kararlar = parse_list_page(r.text)

    # Son sayfa dışında boş sonuç normal değil; checkpoint'in eksik kalmasına yol açmasın.
    if not kararlar and page < total_pages:
        raise ValueError(f"Sayfa {page} boş parse edildi")

    return kararlar

# ── Detay Sayfası Parse ──────────────────────────────────────────────────────
_META_FIELD_MAP = {
    "Dönemi":                       "donemi",
    "Karar No":                     "karar_no",
    "Esas No":                      "esas_no",
    "İlk İnceleme Tarihi":          "ilk_inceleme_tarihi",
    "Karar Tarihi":                 "karar_tarihi",
    "Dosya Sonucu (Karar Türü)":    "karar_turu",
    "Başvuru Türü":                 "basvuru_turu",
    "Resmi Gazete":                 "rg_raw",
    "Basın Duyurusu":               "basin_duyurusu",
    "Karşı Oy":                     "karsi_oy",
    "Kararın Yürürlüğünde Erteleme":"yururluk_erteleme",
    "Raportör":                     "raportör",
}

def _split_anayasa_maddeleri(raw: str) -> list[str]:
    """'60. ve 62. maddeler' → ['60', '62']  |  '1982/10, 1982/13' → ['1982/10', '1982/13']"""
    import re as _re
    # Önce virgül, sonra ' ve ' ile böl
    parts = _re.split(r",| ve ", raw, flags=_re.IGNORECASE)
    result = []
    for p in parts:
        p = p.strip()
        p = _re.sub(r"\s*maddeler?\s*$", "", p, flags=_re.IGNORECASE).strip()
        p = p.rstrip(".")
        if p:
            result.append(p)
    return result


def _parse_normlar_table(table) -> list[dict]:
    """Normlar tablosunu parse et (Tablo 3: kanun_no, madde, sonuç, gerekçe, anayasa)"""
    normlar = []
    last_kanun_no  = ""
    last_kanun_adi = ""

    for row in table.find_all("tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        texts = [c.get_text(" ", strip=True) for c in cells]

        # Başlık satırını atla
        if texts[0].startswith("Normun"):
            continue

        kanun_raw = texts[0].strip()
        madde_no  = texts[1].strip() if len(texts) > 1 else ""
        sonuc     = texts[2].strip() if len(texts) > 2 else ""
        gerekce   = texts[3].strip() if len(texts) > 3 else ""
        anayasa_m = texts[4].strip() if len(texts) > 4 else ""
        erteleme  = texts[5].strip() if len(texts) > 5 else ""

        if kanun_raw:
            # "5271 Ceza Muhakemesi Kanunu" → no=5271, adi=Ceza...
            m = re.match(r"^(\d+)\s+(.+)$", kanun_raw)
            last_kanun_no  = m.group(1) if m else ""
            last_kanun_adi = m.group(2).strip() if m else kanun_raw

        # Boş satır (devam maddesi) veya normal satır — her ikisinde de ekle
        if madde_no:
            normlar.append({
                "kanun_no":          last_kanun_no,
                "kanun_adi":         last_kanun_adi,
                "madde_no":          madde_no,
                "sonuc":             sonuc,
                "gerekce":           gerekce,
                "anayasa_maddeleri": _split_anayasa_maddeleri(anayasa_m),
                "erteleme_suresi":   erteleme,
            })

    return normlar


def _is_meta_table(table) -> bool:
    """Tablo meta alanları tablosu mu? İlk satırda 'Dönemi' veya 'Karar No' var mı?"""
    for row in table.find_all("tr")[:3]:
        cells = row.find_all(["td", "th"])
        if cells and cells[0].get_text(strip=True) in ("Dönemi", "Karar No", "Esas No"):
            return True
    return False

def _is_normlar_table(table) -> bool:
    """Tablo normlar tablosu mu? Başlıkta 'Normun' var mı veya ilk hücre kanun no+adı içeriyor mu?"""
    for row in table.find_all("tr")[:2]:
        cells = row.find_all(["td", "th"])
        if not cells:
            continue
        first = cells[0].get_text(strip=True)
        # Başlık satırı
        if first.startswith("Normun"):
            return True
        # Veri satırı: "5271 Ceza Muhakemesi Kanunu" gibi — hücre sayısı >= 4
        if len(cells) >= 4 and re.match(r"^\d+\s+\S", first):
            return True
    return False


def parse_detail_page(html: str, year: str, no: str) -> dict:
    """Karar detay sayfasından tam metadata çıkar.

    Tablo sayısı değişken (4-5). Meta ve normlar tabloları içerikten tespit edilir:
      - Meta tablosu: 'Dönemi' / 'Karar No' ilk hücresinde olan tablo
      - Normlar tablosu: 'Normun Numarası' başlıklı veya kanun_no + kanun_adi içeren tablo
    """
    soup = BeautifulSoup(html, "html.parser")
    meta = {
        "year":     year,
        "no":       no,
        "karar_id": f"{year}/{no}",
        "pdf_url":  extract_pdf_url_from_detail(html) or build_pdf_urls(year, no)[0],
    }

    tables = soup.find_all("table")

    meta_table    = next((t for t in tables if _is_meta_table(t)),    None)
    normlar_table = next((t for t in tables if _is_normlar_table(t)), None)

    # Meta tablosundan alanları al
    if meta_table:
        for row in meta_table.find_all("tr"):
            cells = row.find_all(["td", "th"])
            if len(cells) < 2:
                continue
            key = cells[0].get_text(" ", strip=True)
            val = cells[1].get_text(" ", strip=True)
            field = _META_FIELD_MAP.get(key)
            if field:
                meta[field] = val

    # Normlar tablosunu parse et
    normlar = _parse_normlar_table(normlar_table) if normlar_table else []

    # RG tarihi ve sayısı ayır: "18/03/2026 - 33200"
    rg_raw = meta.pop("rg_raw", "")
    rg_m = re.match(r"(\d{1,2}/\d{1,2}/\d{4})\s*-\s*(\d+)", rg_raw)
    if rg_m:
        meta["rg_tarihi"] = tr_date_to_iso(rg_m.group(1))
        meta["rg_sayisi"] = rg_m.group(2)
    else:
        meta["rg_tarihi"] = ""
        meta["rg_sayisi"] = ""

    # Tarihleri ISO'ya çevir
    for date_field in ("ilk_inceleme_tarihi", "karar_tarihi"):
        if meta.get(date_field):
            meta[date_field] = tr_date_to_iso(meta[date_field])

    meta["normlar"] = normlar

    # İptal kararı bayrağı — Neo4j IPTAL_ETTI için
    meta["iptal_var"] = any("İptal" in n.get("sonuc", "") for n in normlar)

    # karar_id formatı checkpoint ile tutarlı: "2025_274" (alt çizgi)
    meta["karar_id"] = f"{year}_{no}"

    return meta

# ── PDF İndirme ───────────────────────────────────────────────────────────────
def download_pdf(
    session: requests.Session,
    year: str,
    no: str,
    out_path: Path,
    hash_registry: "HashRegistry",
    extra_urls: list[str] | None = None,
) -> str:
    """Karar PDF'ini indir.
    Döndürür: 'ok' | 'duplicate:{orijinal_karar_id}' | 'not_found' | 'error'
    """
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
            if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
                etag = r.headers.get("ETag", "")
                last_modified = r.headers.get("Last-Modified", "")
                with open(out_path, "wb") as f:
                    for chunk in r.iter_content(65536):
                        f.write(chunk)
                karar_id = f"{year}_{no}"
                orig = hash_registry.check_and_register(
                    out_path,
                    karar_id,
                    etag=etag,
                    last_modified=last_modified,
                )
                if orig:
                    log.debug(f"Duplicate PDF: {karar_id} -> orijinal: {orig}")
                    out_path.unlink()
                    return f"duplicate:{orig}"
                size_kb = out_path.stat().st_size // 1024
                log.debug(f"PDF indirildi: {year}-{no}-nrm.pdf ({size_kb} KB) url={url}")
                return "ok"
            last_error = f"status={r.status_code}"
        except Exception as e:
            last_error = str(e)
        finally:
            if r is not None:
                r.close()

    log.warning(f"PDF yok/indirilemedi: {year}-{no} - {last_error}")
    return "not_found" if (last_error or "").startswith("status=404") else "error"

def register_existing_pdf(pdf_path: Path, karar_id: str, hash_registry: "HashRegistry") -> str:
    """Registry eksikse mevcut dosyayı yeniden indirmeden kayda al."""
    orig = hash_registry.check_and_register(pdf_path, karar_id)
    if orig:
        return f"duplicate:{orig}"
    return "exists"

def check_remote_pdf_change(
    session: requests.Session,
    year: str,
    no: str,
    karar_id: str,
    hash_registry: "HashRegistry",
    extra_urls: list[str] | None = None,
) -> str:
    """Uzak PDF değişti mi kontrol et: not_modified | changed | not_found | unknown."""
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
            if r.status_code == 200 and "pdf" in r.headers.get("Content-Type", "").lower():
                etag = r.headers.get("ETag", "")
                last_modified = r.headers.get("Last-Modified", "")
                hash_registry.update_remote_meta(
                    karar_id,
                    etag=etag,
                    last_modified=last_modified,
                )
                if (
                    (remote_meta.get("etag") and remote_meta.get("etag") == etag) or
                    (remote_meta.get("last_modified") and remote_meta.get("last_modified") == last_modified)
                ):
                    return "not_modified"
                return "changed"
        except Exception as e:
            log.warning(f"Remote PDF kontrol hatası: {year}-{no} | {e}")
            return "unknown"
        finally:
            if r is not None:
                r.close()
    return "not_found"

def isle_karar(
    session: requests.Session | None,
    karar: dict,
    checkpoint: Checkpoint,
    hash_registry: "HashRegistry",
    *,
    remote_check: bool = True,
) -> str:
    """Bir kararı işle: meta + PDF. 'ok'|'skip'|'duplicate'|'error' döner."""
    session = session or get_thread_session()
    year     = karar["year"]
    no       = karar["no"]
    karar_id = karar["karar_id"]

    if checkpoint.is_karar_done(karar_id):
        return "skip"

    meta_path = OUT_DIR / f"meta_{year}_{no}.json"
    pdf_path  = OUT_DIR / f"{year}-{no}-nrm.pdf"

    try:
        # Detay sayfası → meta
        if not meta_path.exists():
            detail_url = DETAIL_URL.format(year=year, no=no)
            r = get_with_retry(session, detail_url)
            meta = parse_detail_page(r.text, year, no)
            # Liste sayfasından gelen ek alanları eklé
            if karar.get("ozet"):
                meta.setdefault("ozet", karar["ozet"])
            meta_path.write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), "utf-8"
            )
        else:
            # Meta zaten var, normlar çıkar
            meta = json.loads(meta_path.read_text("utf-8"))

        pdf_candidates = [meta.get("pdf_url", "")]

        # PDF indir - uzak metadata + local hash ile degisiklik kontrolu
        pdf_status = "exists"
        if not pdf_path.exists():
            pdf_status = download_pdf(
                session, year, no, pdf_path, hash_registry, extra_urls=pdf_candidates
            )
        elif karar_id not in hash_registry.id_index:
            pdf_status = register_existing_pdf(pdf_path, karar_id, hash_registry)
        elif remote_check:
            remote_status = check_remote_pdf_change(
                session, year, no, karar_id, hash_registry, extra_urls=pdf_candidates
            )
            if remote_status == "changed" or hash_registry.has_changed(pdf_path, karar_id):
                log.info(f"PDF değişikliği tespit edildi, yeniden indiriliyor: {karar_id}")
                pdf_path.unlink()
                pdf_status = download_pdf(
                    session, year, no, pdf_path, hash_registry, extra_urls=pdf_candidates
                )
            elif remote_status == "not_found":
                pdf_status = "not_found"
            else:
                pdf_status = "exists"
        else:
            pdf_status = "exists"

        had_pdf = pdf_status in ("ok", "exists")

        if pdf_status.startswith("duplicate:"):
            orig_id = pdf_status.split(":", 1)[1]
            meta["duplicate_of"] = orig_id
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
            checkpoint.mark_karar(karar_id, False)
            log.info(f"~ {year}/{no} DUPLICATE → {orig_id}")
            return "duplicate"

        checkpoint.mark_karar(karar_id, had_pdf)
        iptal = "🔴 İPTAL" if meta.get("iptal_var") else ""
        log.info(f"✓ {year}/{no} {iptal}")
        return "ok"

    except Exception as e:
        log.error(f"Hata: {year}/{no} — {e}")
        return "error"

# ── Ana Akış ─────────────────────────────────────────────────────────────────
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
        log.warning(
            f"Coverage uyarısı: listede {discovered_count}/{total_records} unique karar bulundu"
        )
    if completed_count < discovered_count:
        log.warning(
            f"Coverage uyarısı: işlenen karar sayısı {completed_count}/{discovered_count}"
        )

    last_page_expected = total_records - ((total_pages - 1) * page_size)
    last_page_actual = page_counts.get(total_pages, 0)
    if last_page_expected > 0 and last_page_actual != last_page_expected:
        log.warning(
            f"Son sayfa anomalisi: beklenen {last_page_expected}, görülen {last_page_actual}"
        )

    if missing:
        MISSING_REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
        MISSING_REPORT_FILE.write_text(
            json.dumps(
                {
                    "expected_total": total_records,
                    "discovered_total": discovered_count,
                    "completed_total": completed_count,
                    "missing_total": len(missing),
                    "missing_kararlar": missing,
                    "missing_pages": missing_pages,
                    "retry_list": missing,
                },
                ensure_ascii=False,
                indent=2,
            ),
            "utf-8",
        )
        log.warning(f"Eksik karar raporu yazıldı: {MISSING_REPORT_FILE}")
    elif MISSING_REPORT_FILE.exists():
        MISSING_REPORT_FILE.unlink()

def main():
    parser = argparse.ArgumentParser(description="AYM Norm Kararları İndirici")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--limit",   type=int, default=0, help="Test: sadece N karar")
    parser.add_argument("--reset",   action="store_true", help="Checkpoint sıfırla")
    parser.set_defaults(fast=True)
    parser.add_argument("--no-fast", dest="fast", action="store_false", help="Hiz modunu kapat")
    parser.add_argument("--no-remote-check", action="store_true", help="Uzak PDF degisiklik kontrolunu kapat")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    checkpoint    = Checkpoint(CHECKPOINT_FILE)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE)
    if args.reset:
        checkpoint.reset()
        log.info("Checkpoint sıfırlandı.")

    # Mevcut PDF'leri hash registry'ye kaydet (ilk çalışma veya --reset sonrası)
    if not hash_registry.data:
        existing_pdfs = list(OUT_DIR.glob("*-nrm.pdf"))
        if existing_pdfs:
            log.info(f"Mevcut {len(existing_pdfs)} PDF hash registry'ye kaydediliyor...")
            for pdf in existing_pdfs:
                m = re.match(r"(\d+)-(\d+)-nrm\.pdf", pdf.name)
                if m:
                    karar_id = f"{m.group(1)}_{m.group(2)}"
                    hash_registry.check_and_register(pdf, karar_id)
            hash_registry._save()
            log.info(f"Hash registry hazır: {len(hash_registry.data)} kayıt.")

    # Toplam sayfa sayısını al
    log.info("AYM sayfası taranıyor, toplam karar sayısı alınıyor...")
    scan_session = make_session()
    total_records, total_pages, page_size = get_total_pages(scan_session)
    log.info(
        f"Toplam {total_records} kayıt / {total_pages} sayfa — "
        f"pipeline indirme başlıyor (fiili sayfa boyutu={page_size})..."
    )

    list_req_delay = 0.2 if args.fast else LIST_REQ_DELAY
    remote_check_enabled = not (args.fast or args.no_remote_check)

    ok = skip = error = 0
    total_submitted = 0
    discovered_ids: set[str] = set()
    page_to_ids: dict[int, list[str]] = {}
    page_counts: dict[int, int] = {}

    # Sayfa bazlı ilerle: her sayfanın kararları bitmeden sonraki sayfaya geçme.
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        limit_reached = False

        for page in range(1, total_pages + 1):
            if limit_reached:
                break
            # Sayfaları her çalıştırmada yeniden tara; eksik kararlar böylece otomatik tamamlanır.
            try:
                kararlar = fetch_list_page(scan_session, page, total_pages)
                page_counts[page] = len(kararlar)
                page_to_ids[page] = [k["karar_id"] for k in kararlar]
                discovered_ids.update(k["karar_id"] for k in kararlar)
                log.info(f"Sayfa {page}/{total_pages}: {len(kararlar)} karar")
                checkpoint.mark_page(page)
                time.sleep(list_req_delay)
            except Exception as e:
                log.error(f"Sayfa {page} tarama hatası: {e}")
                kararlar = []

            page_futures = {}
            page_submitted = 0
            page_skipped = 0

            # Her kararı thread pool'a gönder
            for k in kararlar:
                if args.limit and total_submitted >= args.limit:
                    limit_reached = True
                    log.info(f"Limit ({args.limit}) doldu, yeni iş gönderimi durduruluyor...")
                    break
                if not checkpoint.is_karar_done(k["karar_id"]):
                    f = pool.submit(
                        isle_karar,
                        None,
                        k,
                        checkpoint,
                        hash_registry,
                        remote_check=remote_check_enabled,
                    )
                    page_futures[f] = k
                    total_submitted += 1
                    page_submitted += 1
                else:
                    page_skipped += 1

            page_ok = page_error = page_duplicate = 0
            for f in as_completed(page_futures):
                result = f.result()
                if result == "ok":
                    ok += 1
                    page_ok += 1
                elif result == "skip":
                    skip += 1
                    page_skipped += 1
                elif result == "duplicate":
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
            discovered_ids=discovered_ids,
            page_to_ids=page_to_ids,
            page_counts=page_counts,
            total_records=total_records,
            total_pages=total_pages,
            page_size=page_size,
            checkpoint=checkpoint,
        )
    _print_summary(checkpoint)

def _print_summary(checkpoint: Checkpoint):
    data = checkpoint.data
    log.info("=" * 60)
    log.info(f"TAMAMLANDI — Özet:")
    log.info(f"  Toplam karar : {data['toplam_karar']}")
    log.info(f"  Toplam PDF   : {data['toplam_pdf']}")

    # İptal kararları sayısı
    iptal_count = 0
    for meta_file in OUT_DIR.glob("meta_*.json"):
        try:
            m = json.loads(meta_file.read_text("utf-8"))
            if m.get("iptal_var"):
                iptal_count += 1
        except Exception:
            pass
    log.info(f"  İptal kararı : {iptal_count} (Neo4j IPTAL_ETTI için)")

    # Disk kullanımı
    total_size = sum(f.stat().st_size for f in OUT_DIR.rglob("*") if f.is_file())
    log.info(f"  Disk         : {total_size // 1024 // 1024} MB")
    log.info("=" * 60)

if __name__ == "__main__":
    main()
