"""
Specter.ai — mevzuat.gov.tr Konsolide Mevzuat Downloader
=========================================================
mevzuat.gov.tr'deki tüm mevzuat türlerini (Kanun, Yönetmelik, KHK, Tebliğ vb.)
PDF formatında indirir. Her tür için ayrı dizin, SHA-256 hash dedup, checkpoint/resume.

Kaynak: www.mevzuat.gov.tr (DataTables POST API + doğrudan PDF GET)
API   : POST /Anasayfa/MevzuatDatatable (ASP.NET DataTables, anti-forgery token gerekli)
PDF   : GET  /MevzuatMetin/{tur}.{tertip}.{no}.pdf

Yapı:
  data/raw/mevzuatgovtr/{tur_slug}/{tur}.{tertip}.{no}.pdf
  data/raw/mevzuatgovtr/{tur_slug}/meta_{tur}.{tertip}.{no}.json
  data/raw/mevzuatgovtr/{tur_slug}/manifest.json

Registry (data/registry/):
  .checkpoint_mevzuatgovtr.json    — tamamlanan türler, istatistikler
  .hash_registry_mevzuatgovtr.json — SHA-256 hash dedup (v3)
  removed_docs_mevzuatgovtr.jsonl  — manifesten kalkan dokümanlar

Kullanım:
  python scrapers/mevzuatgovtr_downloader.py                    # Tümünü indir
  python scrapers/mevzuatgovtr_downloader.py --tur kanun        # Tek tür
  python scrapers/mevzuatgovtr_downloader.py --tur kanun,khk    # Birden fazla tür
  python scrapers/mevzuatgovtr_downloader.py --workers 2        # Paralel tür işleme
  python scrapers/mevzuatgovtr_downloader.py --doc-workers 4    # Tür başına paralel PDF
  python scrapers/mevzuatgovtr_downloader.py --delay-factor 0.8 # %20 daha hızlı
  python scrapers/mevzuatgovtr_downloader.py --dry-run          # İndirmeden listele
  python scrapers/mevzuatgovtr_downloader.py --limit 3          # İlk 3 tür (test)
  python scrapers/mevzuatgovtr_downloader.py --reset            # Checkpoint sıfırla
"""

import re
import json
import time
import random
import hashlib
import logging
import argparse
import unicodedata
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock, local as thread_local

import requests
from requests.adapters import HTTPAdapter
from bs4 import BeautifulSoup

# ─── Konfigürasyon ────────────────────────────────────────────────────────────

BASE_URL            = "https://www.mevzuat.gov.tr"
DATATABLE_URL       = BASE_URL + "/Anasayfa/MevzuatDatatable"
PDF_URL_FMT         = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.pdf"
DOC_URL_FMT         = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.doc"

DATA_DIR            = Path("data/raw/mevzuatgovtr")
CHECKPOINT_FILE     = Path("data/registry/.checkpoint_mevzuatgovtr.json")
HASH_REGISTRY_FILE  = Path("data/registry/.hash_registry_mevzuatgovtr.json")
REMOVED_DOCS_FILE   = Path("data/registry/removed_docs_mevzuatgovtr.jsonl")
LOG_FILE            = "logs/scrapers/mevzuatgovtr.log"

# Rate limiting — --delay-factor ile çarpılabilir
DELAY_MIN        = 0.3    # liste sayfası / DataTables POST için
DELAY_MAX        = 0.7
PDF_DELAY_MIN    = 0.1    # PDF GET için
PDF_DELAY_MAX    = 0.4

PAGE_SIZE        = 200    # DataTables sayfa başına kayıt
DOC_WORKERS      = 4      # tür başına eş zamanlı PDF indirme
REQUEST_TIMEOUT  = 45
MAX_RETRY        = 3
FLUSH_EVERY      = 5      # N tür işlendikten sonra hash_registry.flush()

_session_local = thread_local()

# ─── Mevzuat Türleri ──────────────────────────────────────────────────────────

MEVZUAT_TURLERI: dict[int, dict] = {
    1:  {"ad": "Kanun",                          "slug": "kanun",                  "etl_kategori": "kanun"},
    2:  {"ad": "Tüzük",                           "slug": "tuzuk",                  "etl_kategori": "tuzuk"},
    3:  {"ad": "Yönetmelik",                      "slug": "yonetmelik",             "etl_kategori": "yonetmelik"},
    4:  {"ad": "Kanun Hükmünde Kararname",        "slug": "khk",                    "etl_kategori": "khk"},
    5:  {"ad": "Mülga Kanun",                     "slug": "mulga_kanun",            "etl_kategori": "mulga_kanun"},
    7:  {"ad": "Kurum ve Kuruluş Yönetmeliği",   "slug": "kurum_yonetmeligi",      "etl_kategori": "yonetmelik"},
    8:  {"ad": "Üniversite Yönetmeliği",          "slug": "universite_yonetmeligi", "etl_kategori": "yonetmelik"},
    9:  {"ad": "Tebliğ",                          "slug": "teblig",                 "etl_kategori": "teblig"},
    10: {"ad": "BKK Yönetmeliği",                 "slug": "bkk_yonetmeligi",        "etl_kategori": "yonetmelik"},
    17: {"ad": "İç Tüzük",                        "slug": "ic_tuzuk",               "etl_kategori": "tuzuk"},
    18: {"ad": "Bakanlar Kurulu Kararı",          "slug": "bkk",                    "etl_kategori": "bkk"},
    19: {"ad": "Cumhurbaşkanlığı Kararnamesi",    "slug": "cbk",                    "etl_kategori": "cbk"},
    20: {"ad": "Cumhurbaşkanı Kararı",            "slug": "cb_karari",              "etl_kategori": "cb_karari"},
    21: {"ad": "Cumhurbaşkanlığı Yönetmeliği",   "slug": "cby",                    "etl_kategori": "yonetmelik"},
}

# slug → tur_kodu reverse lookup (--tur argümanı için)
SLUG_TO_KOD: dict[str, int] = {v["slug"]: k for k, v in MEVZUAT_TURLERI.items()}

# DataTables sütun tanımları — API yanıtındaki alanlarla eşleşmeli
_DT_COLUMNS = [
    "MevzuatNo",
    "MevzuatAdi",
    "MevzuatTur",
    "MevzuatTertip",
    "ResmiGazeteTarihi",
    "ResmiGazeteSayisi",
    "KabulTarihi",
]


# ─── RemovedDocsRegistry ─────────────────────────────────────────────────────

class RemovedDocsRegistry:
    """
    Manifesten kalkan dokümanları takip eden event log (JSONL).

    Event türleri:
      "removed"  — manifeste artık yok (fiziksel silme yok, arşivde tutuluyor)
      "restored" — daha önce kaldırılmış ama tekrar manifest'e girmiş

    Garantiler:
      • Aynı doc için duplicate "removed" event yazılmaz
      • Restore tespiti: fresh_ids içindeki daha önce removed doclar yakalanır
      • Thread-safe (Lock)
    """

    def __init__(self, path: Path):
        self.path  = path
        self.lock  = Lock()
        self.state: dict[str, str] = {}   # doc_id → "removed" | "restored"
        self._load()

    def _load(self):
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

    def _append(self, entry: dict):
        """Lock içinde çağrılmalı. JSONL append — crash durumunda self-healing."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def record_removed(self, doc_id: str, tur_slug: str, tur_adi: str, baslik: str):
        with self.lock:
            if self.state.get(doc_id) == "removed":
                return
            self._append({
                "event":     "removed",
                "doc_id":    doc_id,
                "tur_slug":  tur_slug,
                "tur_adi":   tur_adi,
                "baslik":    baslik,
                "timestamp": datetime.now().isoformat(),
            })
            self.state[doc_id] = "removed"

    def record_restored(self, doc_id: str, tur_slug: str, tur_adi: str, baslik: str):
        with self.lock:
            if self.state.get(doc_id) != "removed":
                return
            self._append({
                "event":     "restored",
                "doc_id":    doc_id,
                "tur_slug":  tur_slug,
                "tur_adi":   tur_adi,
                "baslik":    baslik,
                "timestamp": datetime.now().isoformat(),
            })
            self.state[doc_id] = "restored"

    @property
    def removed_count(self) -> int:
        return sum(1 for v in self.state.values() if v == "removed")

    @property
    def restored_count(self) -> int:
        return sum(1 for v in self.state.values() if v == "restored")


# ─── HashRegistry ─────────────────────────────────────────────────────────────

class HashRegistry:
    """Dosya içerik hash'lerini takip eder (SHA-256, v3).

    İki amaç:
      1. Duplicate tespiti  : farklı doc_id, aynı içerik
      2. Değişiklik tespiti : aynı doc_id, farklı içerik (sunucu güncellemesi)

    Format:
      v1 — düz dict {md5_hex: meta}               (eski, otomatik migrate)
      v2 — {"by_hash": ..., "by_doc_id": ...}      (MD5, otomatik migrate)
      v3 — {"version": 3, "algo": "sha256", ...}   (SHA-256, güncel)
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        self.data: dict[str, dict] = {}       # hash  → meta
        self.doc_index: dict[str, str] = {}   # doc_id → hash
        self._load()

    def _load(self):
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

    def _save(self):
        """Atomik yazım: .tmp → replace — crash-safe."""
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(
            json.dumps(
                {"version": 3, "algo": "sha256", "by_hash": self.data, "by_doc_id": self.doc_index},
                ensure_ascii=False,
            ),
            "utf-8",
        )
        tmp.replace(self.path)

    @staticmethod
    def compute(file_path: Path) -> str:
        """SHA-256 hex digest (64 karakter)."""
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def has_changed(self, file_path: Path, doc_id: str) -> bool:
        """Diskteki dosya kayıtlıdan farklı mı?
        True  → içerik değişmiş veya kayıt yok → yeniden indir
        False → aynı → atla

        v1/v2→v3 lazy migration: MD5 (32 char) tespit edilince SHA-256'ya geç,
        dosyayı yeniden indirmeden registry'i güncelle.
        """
        if doc_id not in self.doc_index:
            return True
        known_hash = self.doc_index[doc_id]

        # Lazy MD5→SHA-256 migration
        if len(known_hash) == 32:
            new_hash = self.compute(file_path)
            try:
                st = file_path.stat()
                new_meta = {"doc_id": doc_id, "path": str(file_path), "tur": "",
                            "size": st.st_size, "mtime": st.st_mtime}
            except OSError:
                new_meta = {"doc_id": doc_id, "path": str(file_path), "tur": ""}
            with self.lock:
                old_meta = self.data.pop(known_hash, new_meta)
                old_meta.update({"size": new_meta.get("size"), "mtime": new_meta.get("mtime")})
                self.data[new_hash]    = old_meta
                self.doc_index[doc_id] = new_hash
                snapshot = (dict(self.data), dict(self.doc_index))
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                    ensure_ascii=False,
                ),
                "utf-8",
            )
            tmp.replace(self.path)
            return False

        # mtime + size pre-filter (fast path)
        meta = self.data.get(known_hash, {})
        if meta.get("size") is not None and meta.get("mtime") is not None:
            try:
                st = file_path.stat()
                if st.st_size == meta["size"] and abs(st.st_mtime - meta["mtime"]) < 1.0:
                    return False
            except OSError:
                pass

        # Hash hesapla (slow path)
        actual_hash = self.compute(file_path)
        if actual_hash == known_hash:
            try:
                st = file_path.stat()
                with self.lock:
                    if known_hash in self.data:
                        self.data[known_hash]["size"]  = st.st_size
                        self.data[known_hash]["mtime"] = st.st_mtime
            except OSError:
                pass
            return False
        return True

    def check_and_register(self, file_path: Path, doc_id: str, tur: str) -> str | None:
        """Dosyayı hashle. Duplicate ise orijinal yolu döndür, yoksa None."""
        digest = self.compute(file_path)
        try:
            st       = file_path.stat()
            st_size  = st.st_size
            st_mtime = st.st_mtime
        except OSError:
            st_size = st_mtime = None
        snapshot = None
        with self.lock:
            if digest in self.data and self.data[digest]["doc_id"] != doc_id:
                return self.data[digest]["path"]
            old_digest = self.doc_index.get(doc_id)
            if old_digest and old_digest != digest and old_digest in self.data:
                del self.data[old_digest]
            self.data[digest]      = {"doc_id": doc_id, "path": str(file_path),
                                      "tur": tur, "size": st_size, "mtime": st_mtime}
            self.doc_index[doc_id] = digest
            if len(self.data) % 10 == 0:
                snapshot = (dict(self.data), dict(self.doc_index))
        if snapshot:
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                    ensure_ascii=False,
                ),
                "utf-8",
            )
            tmp.replace(self.path)
        return None

    def flush(self):
        """Bekleyen değişiklikleri diske yaz — atomik, v3 format."""
        with self.lock:
            snapshot = (dict(self.data), dict(self.doc_index))
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(
            json.dumps(
                {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                ensure_ascii=False,
            ),
            "utf-8",
        )
        tmp.replace(self.path)


# ─── Checkpoint ───────────────────────────────────────────────────────────────

class Checkpoint:
    """
    Tür bazlı ilerlemeyi takip eder.

    Not: Tür içi doküman atlama kararı hash_registry.has_changed() ile
    dosya bazında alınır. Checkpoint yalnızca istatistik/loglama amaçlıdır.
    """

    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                with open(self.path, encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {
            "tamamlanan_turler": [],
            "atlanan_turler":    [],
            "toplam_dokuman":    0,
            "toplam_byte":       0,
            "baslangic":         datetime.now().isoformat(),
            "son_guncelleme":    None,
        }

    def _save(self):
        self.data["son_guncelleme"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)

    def tur_tamamlandi_mi(self, tur_kodu: int) -> bool:
        return tur_kodu in self.data["tamamlanan_turler"]

    def tur_tamamla(self, tur_kodu: int, doc_sayisi: int, byte_toplam: int):
        with self.lock:
            if tur_kodu not in self.data["tamamlanan_turler"]:
                self.data["tamamlanan_turler"].append(tur_kodu)
            self.data["toplam_dokuman"] += doc_sayisi
            self.data["toplam_byte"]    += byte_toplam
            self._save()

    def tur_atla(self, tur_kodu: int, sebep: str):
        with self.lock:
            if not any(t["kod"] == tur_kodu for t in self.data["atlanan_turler"]):
                self.data["atlanan_turler"].append({"kod": tur_kodu, "sebep": sebep})
            self._save()

    @property
    def stats(self) -> dict:
        return {
            "tamamlanan": len(self.data["tamamlanan_turler"]),
            "atlanan":    len(self.data["atlanan_turler"]),
            "dokuman":    self.data["toplam_dokuman"],
            "mb":         round(self.data["toplam_byte"] / 1024 / 1024, 1),
        }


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


logger = logging.getLogger("mevzuatgovtr")


# ─── Yardımcı Fonksiyonlar ────────────────────────────────────────────────────

def slugify(text: str) -> str:
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    text = text.translate(tr_map).lower()
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "_", text)
    return text.strip("_")[:60]


def parse_date_dmY(raw: str) -> str | None:
    """'DD.MM.YYYY' veya 'DD/MM/YYYY' → 'YYYY-MM-DD'. Geçersizse None."""
    if not raw:
        return None
    m = re.search(r"(\d{1,2})[./](\d{1,2})[./](\d{4})", raw.strip())
    if m:
        return f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
    return None


def validate_pdf(data: bytes) -> bool:
    """İlk 4 byte %PDF kontrolü — bozuk/HTML yanıtı filtrele."""
    return data[:4] == b"%PDF"


# ─── HTTP ─────────────────────────────────────────────────────────────────────

def extract_antiforgery_token(html: str) -> str:
    """ASP.NET anti-forgery token'ı HTML'den çıkar."""
    soup = BeautifulSoup(html, "html.parser")
    inp = soup.find("input", {"name": "__RequestVerificationToken"})
    if inp:
        return inp.get("value", "")
    # Meta tag olarak da gelebilir
    meta = soup.find("meta", {"name": "RequestVerificationToken"})
    if meta:
        return meta.get("content", "")
    return ""


def build_session(warmup: bool = True) -> requests.Session:
    """HTTP session oluştur.

    warmup=True : Ana sayfa GET → cookie + anti-forgery token al.
                  DataTables POST yapacak session'lar için zorunlu.
    warmup=False: PDF indiren inner worker thread'ler için — GET only, token gereksiz.
    """
    s = requests.Session()
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Referer": BASE_URL + "/",
    })
    adapter = HTTPAdapter(pool_connections=10, pool_maxsize=20)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s._mgvtr_token = ""  # token attribute
    if warmup:
        try:
            r = s.get(BASE_URL + "/", timeout=20)
            if r.status_code == 200:
                s._mgvtr_token = extract_antiforgery_token(r.text)
        except Exception:
            pass
    return s


def refresh_token(session: requests.Session) -> str:
    """Anti-forgery token'ı yenile (400/403 sonrası çağrılır)."""
    try:
        r = session.get(BASE_URL + "/", timeout=20)
        if r.status_code == 200:
            token = extract_antiforgery_token(r.text)
            session._mgvtr_token = token
            return token
    except Exception:
        pass
    return ""


def get_thread_session() -> requests.Session:
    """PDF worker thread başına tek session (warmup=False, token gerekmez)."""
    if not hasattr(_session_local, "session"):
        _session_local.session = build_session(warmup=False)
    return _session_local.session


def safe_get(
    session: requests.Session,
    url: str,
    delay_min: float = PDF_DELAY_MIN,
    delay_max: float = PDF_DELAY_MAX,
    stream: bool = False,
) -> requests.Response | None:
    """Rate limiting + retry ile HTTP GET."""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            time.sleep(random.uniform(delay_min, delay_max))
            r = session.get(url, timeout=REQUEST_TIMEOUT, stream=stream)
            if r.status_code == 200:
                return r
            elif r.status_code == 404:
                return None
            elif r.status_code == 429:
                wait = 20 * attempt
                logger.warning(f"Rate limit (GET): {wait}s bekleniyor — {url}")
                time.sleep(wait)
            else:
                logger.warning(f"HTTP {r.status_code} (GET): {url} (deneme {attempt}/{MAX_RETRY})")
                time.sleep(5 * attempt)
        except requests.exceptions.Timeout:
            logger.warning(f"Timeout (GET): {url} (deneme {attempt}/{MAX_RETRY})")
            time.sleep(5 * attempt)
        except requests.exceptions.RequestException as e:
            logger.warning(f"Request hatası (GET): {e} (deneme {attempt}/{MAX_RETRY})")
            time.sleep(5 * attempt)
    logger.error(f"GET başarısız (tüm denemeler tükendi): {url}")
    return None


def safe_post(
    session: requests.Session,
    url: str,
    data: dict,
    delay_min: float = DELAY_MIN,
    delay_max: float = DELAY_MAX,
) -> requests.Response | None:
    """Rate limiting + retry ile HTTP POST."""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            time.sleep(random.uniform(delay_min, delay_max))
            r = session.post(url, data=data, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                return r
            elif r.status_code in (400, 403):
                # Anti-forgery token hatası — caller yenileyecek
                return r
            elif r.status_code == 429:
                wait = 20 * attempt
                logger.warning(f"Rate limit (POST): {wait}s bekleniyor")
                time.sleep(wait)
            else:
                logger.warning(f"HTTP {r.status_code} (POST): {url} (deneme {attempt}/{MAX_RETRY})")
                time.sleep(5 * attempt)
        except requests.exceptions.Timeout:
            logger.warning(f"Timeout (POST): {url} (deneme {attempt}/{MAX_RETRY})")
            time.sleep(5 * attempt)
        except requests.exceptions.RequestException as e:
            logger.warning(f"Request hatası (POST): {e} (deneme {attempt}/{MAX_RETRY})")
            time.sleep(5 * attempt)
    logger.error(f"POST başarısız (tüm denemeler tükendi): {url}")
    return None


# ─── DataTables API ───────────────────────────────────────────────────────────

def build_dt_request(tur_kodu: int, start: int, length: int, token: str, draw: int = 1) -> dict:
    """DataTables server-side POST gövdesi oluştur."""
    data = {
        "draw":                       str(draw),
        "start":                      str(start),
        "length":                     str(length),
        "search[value]":              "",
        "search[regex]":              "false",
        "order[0][column]":           "0",
        "order[0][dir]":              "asc",
        # mevzuat.gov.tr özel parametreler
        "MevzuatTur":                 str(tur_kodu),
        "AranacakIfade":              "",
        "AranacakYer":                "1",
        "TamCumle":                   "false",
        "MevzuatNo":                  "",
        "BaslangicTarihi":            "",
        "BitisTarihi":                "",
        "__RequestVerificationToken": token,
    }
    for i, col in enumerate(_DT_COLUMNS):
        data[f"columns[{i}][data]"]           = col
        data[f"columns[{i}][name]"]           = ""
        data[f"columns[{i}][searchable]"]     = "true"
        data[f"columns[{i}][orderable]"]      = "true"
        data[f"columns[{i}][search][value]"]  = ""
        data[f"columns[{i}][search][regex]"]  = "false"
    return data


def fetch_tur_doc_list(session: requests.Session, tur_kodu: int, tur_adi: str) -> list[dict]:
    """
    DataTables API'yi paginate ederek tüm dokümanları çek.
    Anti-forgery token 400/403 dönünce otomatik yenilenir (1 kez).
    Returns: [{doc_id, mevzuat_no, mevzuat_tertip, mevzuat_adi, rg_tarihi,
               rg_sayisi, kabul_tarihi, pdf_url, tur_kodu}]
    """
    token   = getattr(session, "_mgvtr_token", "")
    docs    = []
    start   = 0
    draw    = 1
    total   = None  # ilk yanıtta öğrenilir

    while True:
        req_data = build_dt_request(tur_kodu, start, PAGE_SIZE, token, draw)
        r = safe_post(session, DATATABLE_URL, req_data)

        if r is None:
            logger.error(f"  [TÜR {tur_kodu}] API yanıt vermedi (start={start})")
            break

        # Token hatası: bir kez yenile
        if r.status_code in (400, 403):
            logger.info(f"  [TÜR {tur_kodu}] Anti-forgery token yenileniyor...")
            new_token = refresh_token(session)
            if not new_token:
                logger.error(f"  [TÜR {tur_kodu}] Token yenilemesi başarısız, tür atlanıyor")
                return []
            token = new_token
            draw += 1
            req_data = build_dt_request(tur_kodu, start, PAGE_SIZE, token, draw)
            r = safe_post(session, DATATABLE_URL, req_data)
            if r is None or r.status_code != 200:
                logger.error(f"  [TÜR {tur_kodu}] Token yenilemesi sonrası da başarısız")
                return []

        try:
            payload = r.json()
        except Exception as e:
            logger.error(f"  [TÜR {tur_kodu}] JSON parse hatası: {e}")
            break

        if total is None:
            total = payload.get("recordsTotal", 0)
            logger.info(f"  [TÜR {tur_kodu}] {tur_adi}: toplam {total} doküman")

        batch = payload.get("data", [])
        if not batch:
            break

        for row in batch:
            no     = str(row.get("MevzuatNo", "")).strip()
            tertip = str(row.get("MevzuatTertip", "5")).strip()
            adi    = str(row.get("MevzuatAdi", "")).strip()

            if not no:
                continue

            doc_id = f"{tur_kodu}.{tertip}.{no}"
            docs.append({
                "doc_id":          doc_id,
                "mevzuat_no":      no,
                "mevzuat_tertip":  tertip,
                "mevzuat_adi":     adi,
                "tur_kodu":        tur_kodu,
                "rg_tarihi":       parse_date_dmY(str(row.get("ResmiGazeteTarihi", ""))),
                "rg_sayisi":       str(row.get("ResmiGazeteSayisi", "")).strip(),
                "kabul_tarihi":    parse_date_dmY(str(row.get("KabulTarihi", ""))),
                "pdf_url":         PDF_URL_FMT.format(tur=tur_kodu, tertip=tertip, no=no),
            })

        start += len(batch)
        draw  += 1

        if start % 1000 == 0 or start >= (total or 0):
            logger.info(f"  [TÜR {tur_kodu}] {start}/{total} listelendi...")

        if start >= (total or 0):
            break

    return docs


# ─── İndirme Fonksiyonu ───────────────────────────────────────────────────────

def download_doc(
    session: requests.Session,
    doc: dict,
    out_dir: Path,
    hash_registry: HashRegistry,
    tur_slug: str,
    dry_run: bool = False,
) -> dict:
    """
    Tek dokümanı indir.
    Önce PDF dener; 404 ise .doc formatına düşer.
    Hash eşleşirse indirimez (skip).
    Duplicate tespiti: aynı içerik farklı doc_id → duplicate sayılır.

    Returns: {"doc_id", "status", "format", "path", "bytes"}
    """
    doc_id = doc["doc_id"]
    no     = doc["mevzuat_no"]
    tertip = doc["mevzuat_tertip"]
    tur    = doc["tur_kodu"]

    if dry_run:
        return {"doc_id": doc_id, "status": "dry_run", "format": "-", "path": "", "bytes": 0}

    # Beklenen dosya yolları
    pdf_path = out_dir / f"{tur}_{tertip}_{no}.pdf"
    doc_path = out_dir / f"{tur}_{tertip}_{no}.doc"
    meta_path = out_dir / f"meta_{tur}_{tertip}_{no}.json"

    # Mevcut dosya varsa hash kontrolü
    for existing_path in (pdf_path, doc_path):
        if existing_path.exists():
            if not hash_registry.has_changed(existing_path, doc_id):
                return {"doc_id": doc_id, "status": "skip", "format": existing_path.suffix[1:],
                        "path": str(existing_path), "bytes": 0}
            break  # değişmiş → yeniden indir

    # PDF dene
    pdf_url = doc["pdf_url"]
    r = safe_get(session, pdf_url, delay_min=PDF_DELAY_MIN, delay_max=PDF_DELAY_MAX, stream=True)

    fmt = None
    out_path = None

    if r is not None:
        content = r.content
        if validate_pdf(content):
            fmt      = "pdf"
            out_path = pdf_path
        else:
            # PDF URL 200 döndü ama içerik PDF değil (HTML hata sayfası vb.)
            r = None

    # PDF yoksa .doc dene
    if r is None:
        doc_url = DOC_URL_FMT.format(tur=tur, tertip=tertip, no=no)
        r2 = safe_get(session, doc_url, delay_min=PDF_DELAY_MIN, delay_max=PDF_DELAY_MAX, stream=True)
        if r2 is not None:
            content  = r2.content
            fmt      = "doc"
            out_path = doc_path
        else:
            logger.warning(f"  PDF + DOC bulunamadı: {doc_id}")
            return {"doc_id": doc_id, "status": "not_found", "format": "-", "path": "", "bytes": 0}

    if not content:
        return {"doc_id": doc_id, "status": "empty", "format": fmt or "-", "path": "", "bytes": 0}

    # Atomik yazım: .part → rename
    part = Path(str(out_path) + ".part")
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(content)
        part.replace(out_path)
    except Exception as e:
        logger.warning(f"  Yazma hatası {doc_id}: {e}")
        if part.exists():
            part.unlink()
        return {"doc_id": doc_id, "status": "write_error", "format": fmt, "path": "", "bytes": 0}

    # Hash kayıt — duplicate kontrolü
    orig_path = hash_registry.check_and_register(out_path, doc_id, tur_slug)
    if orig_path:
        logger.debug(f"  Duplicate: {doc_id} → {orig_path}")
        return {"doc_id": doc_id, "status": "duplicate", "format": fmt,
                "path": str(out_path), "bytes": len(content)}

    # Metadata — atomik yazım
    meta = {
        "doc_id":         doc_id,
        "tur_kodu":       tur,
        "tur_adi":        MEVZUAT_TURLERI[tur]["ad"],
        "tur_slug":       tur_slug,
        "mevzuat_no":     no,
        "mevzuat_tertip": tertip,
        "mevzuat_adi":    doc["mevzuat_adi"],
        "rg_tarihi":      doc.get("rg_tarihi"),
        "rg_sayisi":      doc.get("rg_sayisi"),
        "kabul_tarihi":   doc.get("kabul_tarihi"),
        "format":         fmt,
        "pdf_url":        pdf_url,
        "boyut_byte":     len(content),
        "indirme_tarihi": datetime.now().isoformat(),
    }
    meta_part = Path(str(meta_path) + ".part")
    try:
        meta_part.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
        meta_part.replace(meta_path)
    except Exception as e:
        logger.warning(f"  Meta yazma hatası {doc_id}: {e}")
        if meta_part.exists():
            meta_part.unlink()

    return {
        "doc_id": doc_id,
        "status": "ok",
        "format": fmt,
        "path":   str(out_path),
        "bytes":  len(content),
    }


# ─── Tür İşleyici ─────────────────────────────────────────────────────────────

def isle_tur(
    tur_kodu: int,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    removed_registry: RemovedDocsRegistry,
    dry_run: bool = False,
    manifest_ttl_days: int = 7,
    doc_workers: int = DOC_WORKERS,
) -> dict:
    """
    Tek bir mevzuat türünün tüm dokümanlarını indir.
    Her tür kendi session'ını oluşturur (warmup=True, anti-forgery token alır).
    """
    tur_info = MEVZUAT_TURLERI[tur_kodu]
    tur_adi  = tur_info["ad"]
    tur_slug = tur_info["slug"]
    tur_dir  = DATA_DIR / tur_slug
    tur_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = tur_dir / "manifest.json"

    # Manifest TTL kontrolü
    docs = None
    if manifest_path.exists():
        try:
            cached  = json.loads(manifest_path.read_text("utf-8"))
            cekme   = datetime.fromisoformat(cached.get("cekme_tarihi", "2000-01-01"))
            yas_gun = (datetime.now() - cekme).days
            if yas_gun <= manifest_ttl_days:
                docs = cached.get("docs")
                logger.info(
                    f"[TÜR] {tur_adi} — manifest önbellekten "
                    f"({len(docs)} dok, {yas_gun}g önce)"
                )
            else:
                docs = cached.get("docs")   # diff için önce bellekte tut
                logger.info(
                    f"[TÜR] {tur_adi} — manifest {yas_gun}g eski, "
                    f"yenileniyor ({len(docs or [])} eski dok bellekte)"
                )
                manifest_path.unlink()
        except Exception:
            docs = None

    if docs is None:
        logger.info(f"[TÜR] {tur_adi} — liste çekiliyor (DataTables API)...")
        session    = build_session(warmup=True)
        fresh_docs = fetch_tur_doc_list(session, tur_kodu, tur_adi)

        if not fresh_docs:
            logger.warning(f"  Doküman bulunamadı: {tur_adi}")
            checkpoint.tur_atla(tur_kodu, "liste_bos")
            return {"tur_kodu": tur_kodu, "doc_count": 0, "ok": 0, "skip": 0, "fail": 0}

        # Atomik manifest yazım
        if not dry_run:
            manifest_data = {
                "tur_kodu":     tur_kodu,
                "tur_adi":      tur_adi,
                "tur_slug":     tur_slug,
                "docs":         fresh_docs,
                "cekme_tarihi": datetime.now().isoformat(),
            }
            manifest_tmp = Path(str(manifest_path) + ".tmp")
            manifest_tmp.write_text(
                json.dumps(manifest_data, ensure_ascii=False, indent=2), "utf-8"
            )
            manifest_tmp.replace(manifest_path)

        # Removed / restored tespiti
        old_ids   = {d["doc_id"] for d in (docs or [])}
        fresh_ids = {d["doc_id"] for d in fresh_docs}
        fresh_map = {d["doc_id"]: d for d in fresh_docs}

        silinen = old_ids - fresh_ids
        if silinen:
            old_map = {d["doc_id"]: d for d in (docs or [])}
            for sid in silinen:
                d = old_map.get(sid, {})
                removed_registry.record_removed(sid, tur_slug, tur_adi, d.get("mevzuat_adi", ""))
                logger.info(f"  ⚠ Manifeste artık yok: {sid}")

        geri_gelenler = fresh_ids & {
            did for did, state in removed_registry.state.items() if state == "removed"
        }
        for gid in geri_gelenler:
            d = fresh_map.get(gid, {})
            removed_registry.record_restored(gid, tur_slug, tur_adi, d.get("mevzuat_adi", ""))
            logger.info(f"  ✓ Daha önce silinen döndü: {gid}")

        docs = fresh_docs

    # PDF'leri paralel indir
    sonuclar = {
        "ok": 0, "skip": 0, "duplicate": 0,
        "failed": 0, "write_error": 0, "not_found": 0,
        "empty": 0, "dry_run": 0,
    }
    toplam_byte = 0
    sonuc_lock  = Lock()

    def _indir(doc):
        try:
            s = get_thread_session()
            return download_doc(s, doc, tur_dir, hash_registry, tur_slug, dry_run=dry_run)
        except Exception as e:
            logger.error(f"  İç hata {doc.get('doc_id', '?')}: {e}")
            return {"doc_id": doc.get("doc_id", "?"), "status": "failed",
                    "format": "?", "path": "", "bytes": 0}

    with ThreadPoolExecutor(max_workers=doc_workers) as inner:
        futures = {inner.submit(_indir, doc): doc for doc in docs}
        for i, future in enumerate(as_completed(futures), 1):
            try:
                sonuc = future.result()
            except Exception as e:
                logger.error(f"  Future hatası: {e}")
                sonuc = {"status": "failed", "bytes": 0}
            status = sonuc.get("status", "failed")
            with sonuc_lock:
                if status in sonuclar:
                    sonuclar[status] += 1
                else:
                    sonuclar["failed"] += 1
                toplam_byte += sonuc.get("bytes", 0)

            if i % 100 == 0:
                logger.info(
                    f"  [{i}/{len(docs)}] {tur_adi[:40]} — "
                    f"ok:{sonuclar['ok']} skip:{sonuclar['skip']} "
                    f"dup:{sonuclar['duplicate']} yok:{sonuclar['not_found']} "
                    f"err:{sonuclar['failed'] + sonuclar['write_error']}"
                )

    checkpoint.tur_tamamla(tur_kodu, sonuclar["ok"], toplam_byte)

    mb      = round(toplam_byte / 1024 / 1024, 1)
    err_top = sonuclar["failed"] + sonuclar["write_error"] + sonuclar["empty"]
    dup_str = f" dup:{sonuclar['duplicate']}" if sonuclar["duplicate"] else ""
    nf_str  = f" yok:{sonuclar['not_found']}" if sonuclar["not_found"] else ""
    err_str = f" err:{err_top}" if err_top else ""
    logger.info(
        f"  ✓ {tur_adi}: {len(docs)} dok | "
        f"ok:{sonuclar['ok']} skip:{sonuclar['skip']}"
        f"{dup_str}{nf_str}{err_str} | {mb} MB"
    )

    return {
        "tur_kodu":  tur_kodu,
        "doc_count": len(docs),
        **sonuclar,
        "fail": err_top,
        "mb":   mb,
    }


# ─── Ana Akış ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Specter.ai — mevzuat.gov.tr Downloader")
    parser.add_argument(
        "--tur",
        type=str, default=None,
        help=f"İndirilecek tür(ler), slug ile virgülle ayrılmış. "
             f"Geçerli değerler: {', '.join(SLUG_TO_KOD)}"
    )
    parser.add_argument("--limit",            type=int,   default=None,  help="Test için max tür sayısı")
    parser.add_argument("--workers",          type=int,   default=2,     help="Paralel tür thread (varsayılan 2)")
    parser.add_argument("--doc-workers",      type=int,   default=DOC_WORKERS, help=f"Tür içi paralel PDF (varsayılan {DOC_WORKERS})")
    parser.add_argument("--delay-factor",     type=float, default=1.0,   help="Gecikme çarpanı (1.0=normal, 0.8=hızlı)")
    parser.add_argument("--manifest-ttl-days",type=int,   default=7,     help="Manifest önbellek süresi gün (varsayılan 7)")
    parser.add_argument("--dry-run",          action="store_true",       help="İndirmeden listele")
    parser.add_argument("--reset",            action="store_true",       help="Checkpoint sıfırla")
    args = parser.parse_args()

    # Delay factor uygula
    if args.delay_factor != 1.0:
        global DELAY_MIN, DELAY_MAX, PDF_DELAY_MIN, PDF_DELAY_MAX
        DELAY_MIN     = round(DELAY_MIN     * args.delay_factor, 3)
        DELAY_MAX     = round(DELAY_MAX     * args.delay_factor, 3)
        PDF_DELAY_MIN = round(PDF_DELAY_MIN * args.delay_factor, 3)
        PDF_DELAY_MAX = round(PDF_DELAY_MAX * args.delay_factor, 3)

    setup_logging()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REMOVED_DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)

    if args.reset and CHECKPOINT_FILE.exists():
        CHECKPOINT_FILE.unlink()
        logger.info("Checkpoint sıfırlandı.")

    checkpoint       = Checkpoint(CHECKPOINT_FILE)
    hash_registry    = HashRegistry(HASH_REGISTRY_FILE)
    removed_registry = RemovedDocsRegistry(REMOVED_DOCS_FILE)

    # Tür listesini belirle
    if args.tur:
        sluglar = [s.strip() for s in args.tur.split(",")]
        secilen = []
        for s in sluglar:
            if s not in SLUG_TO_KOD:
                logger.error(f"Bilinmeyen tür: '{s}'. Geçerliler: {', '.join(SLUG_TO_KOD)}")
                return
            secilen.append(SLUG_TO_KOD[s])
        tur_listesi = secilen
    else:
        tur_listesi = list(MEVZUAT_TURLERI.keys())

    if args.limit:
        tur_listesi = tur_listesi[:args.limit]

    dw  = args.doc_workers
    ttl = args.manifest_ttl_days

    logger.info("=" * 65)
    logger.info(f"  Specter.ai — mevzuat.gov.tr Downloader")
    logger.info(f"  Tür thread     : {args.workers}  |  PDF thread/tür: {dw}")
    logger.info(f"  Gecikme        : liste {DELAY_MIN}-{DELAY_MAX}s  |  PDF {PDF_DELAY_MIN}-{PDF_DELAY_MAX}s"
                + (f"  (factor={args.delay_factor})" if args.delay_factor != 1.0 else ""))
    logger.info(f"  Çıktı dizini   : {DATA_DIR.resolve()}")
    logger.info(f"  Manifest TTL   : {ttl} gün")
    logger.info(f"  Dry-run        : {args.dry_run}")
    logger.info(f"  İşlenecek türler ({len(tur_listesi)}):")
    for k in tur_listesi:
        logger.info(f"    [{k:2d}] {MEVZUAT_TURLERI[k]['ad']}")
    logger.info("=" * 65)

    if args.dry_run:
        logger.info("DRY RUN — dokümanlar listeleniyor, indirilmiyor")
        session = build_session(warmup=True)
        for tur_kodu in tur_listesi[:3]:
            tur_info = MEVZUAT_TURLERI[tur_kodu]
            docs = fetch_tur_doc_list(session, tur_kodu, tur_info["ad"])
            logger.info(f"\n{tur_info['ad']}: {len(docs)} doküman")
            for d in docs[:3]:
                logger.info(f"  {d['doc_id']} — {d['mevzuat_adi'][:70]} | RG: {d['rg_tarihi']}")
        return

    tur_sonuclari = []

    if args.workers == 1:
        for i, tur_kodu in enumerate(tur_listesi, 1):
            sonuc = isle_tur(
                tur_kodu, checkpoint, hash_registry, removed_registry,
                dry_run=args.dry_run, manifest_ttl_days=ttl, doc_workers=dw
            )
            tur_sonuclari.append(sonuc)
            if i % FLUSH_EVERY == 0:
                hash_registry.flush()
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(
                    isle_tur, k, checkpoint, hash_registry, removed_registry,
                    args.dry_run, ttl, dw
                ): k
                for k in tur_listesi
            }
            for i, future in enumerate(as_completed(futures), 1):
                tur_kodu = futures[future]
                try:
                    sonuc = future.result()
                    tur_sonuclari.append(sonuc)
                except Exception as e:
                    logger.error(f"Thread hatası {MEVZUAT_TURLERI[tur_kodu]['ad']}: {e}")
                if i % FLUSH_EVERY == 0:
                    hash_registry.flush()

    # Garantili son flush
    hash_registry.flush()

    # Konsolide rapor
    toplam_ok      = sum(s.get("ok",         0) for s in tur_sonuclari)
    toplam_skip    = sum(s.get("skip",        0) for s in tur_sonuclari)
    toplam_dup     = sum(s.get("duplicate",   0) for s in tur_sonuclari)
    toplam_nf      = sum(s.get("not_found",   0) for s in tur_sonuclari)
    toplam_fail    = sum(s.get("fail",        0) for s in tur_sonuclari)
    toplam_mb      = sum(s.get("mb",          0) for s in tur_sonuclari)
    stats          = checkpoint.stats

    logger.info("")
    logger.info("=" * 65)
    logger.info(f"  ✅ İNDİRME TAMAMLANDI")
    logger.info(f"  İşlenen tür     : {len(tur_sonuclari)}")
    logger.info(f"  Atlanan tür     : {stats['atlanan']}")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  İndirilen (ok)  : {toplam_ok:,}")
    logger.info(f"  Atlanan (skip)  : {toplam_skip:,}")
    logger.info(f"  Duplicate       : {toplam_dup:,}")
    logger.info(f"  PDF bulunamadı  : {toplam_nf:,}")
    logger.info(f"  Toplam boyut    : {toplam_mb:.1f} MB")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  Başarısız       : {toplam_fail:,}")
    if removed_registry.removed_count:
        logger.info(f"  ⚠ Silinen dok.  : {removed_registry.removed_count} (arşivde)")
    if removed_registry.restored_count:
        logger.info(f"  ✓ Geri dönen    : {removed_registry.restored_count}")
    logger.info(f"  ─────────────────────────────────────────")
    # Tür bazlı özet
    for s in sorted(tur_sonuclari, key=lambda x: -x.get("ok", 0)):
        tur_adi = MEVZUAT_TURLERI.get(s["tur_kodu"], {}).get("ad", str(s["tur_kodu"]))
        nf_s    = f" yok:{s.get('not_found', 0)}" if s.get("not_found") else ""
        logger.info(
            f"  [{s['tur_kodu']:2d}] {tur_adi:<40} "
            f"ok:{s.get('ok', 0):5d} skip:{s.get('skip', 0):5d}{nf_s}"
        )
    logger.info("=" * 65)


if __name__ == "__main__":
    main()
