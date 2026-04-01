"""
Specter.ai — mevzuat.gov.tr Konsolide Mevzuat Downloader
=========================================================
mevzuat.gov.tr'deki tüm mevzuat türlerini (Kanun, Yönetmelik, KHK, Tebliğ vb.)
PDF formatında indirir. Tek sorgu (MevzuatTur=0, GenelArama=True) ile tüm
18,819 benzersiz dokümanı çeker; her dokümanı row['mevzuatTur'] koduna göre
doğru dizine kaydeder. SHA-256 hash dedup, checkpoint/resume.

Kaynak: www.mevzuat.gov.tr (DataTables POST API + doğrudan PDF GET)
API   : POST /Anasayfa/MevzuatDatatable (JSON body, MevzuatTur=0, GenelArama=True)
PDF   : GET  /MevzuatMetin/{tur}.{tertip}.{no}.pdf

Yapı:
  data/raw/mevzuatgovtr/{tur_slug}/{tur}.{tertip}.{no}.pdf
  data/raw/mevzuatgovtr/{tur_slug}/meta_{tur}.{tertip}.{no}.json
  data/raw/mevzuatgovtr/{tur_slug}/manifest.json

Registry (data/registry/):
  .checkpoint_mevzuatgovtr.json    — tamamlanma durumu, istatistikler
  .hash_registry_mevzuatgovtr.json — SHA-256 hash dedup (v3)
  removed_docs_mevzuatgovtr.jsonl  — manifesten kalkan dokümanlar

Kullanım:
  python scrapers/mevzuatgovtr_downloader.py                    # Tümünü indir
  python scrapers/mevzuatgovtr_downloader.py --doc-workers 4    # Paralel PDF indirme
  python scrapers/mevzuatgovtr_downloader.py --delay-factor 0.8 # %20 daha hızlı
  python scrapers/mevzuatgovtr_downloader.py --dry-run          # İndirmeden listele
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

# ─── Konfigürasyon ────────────────────────────────────────────────────────────

BASE_URL            = "https://www.mevzuat.gov.tr"
DATATABLE_URL       = BASE_URL + "/Anasayfa/MevzuatDatatable"
PDF_URL_FMT         = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.pdf"
DOC_URL_FMT         = BASE_URL + "/MevzuatMetin/{tur}.{tertip}.{no}.doc"
BROWSE_URL_FMT      = BASE_URL + "/mevzuat?MevzuatNo={no}&MevzuatTur={tur}&MevzuatTertip={tertip}"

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
DOC_WORKERS      = 4      # eş zamanlı PDF indirme
REQUEST_TIMEOUT  = 45
MAX_RETRY        = 3
FLUSH_EVERY      = 500    # N doküman işlendikten sonra hash_registry.flush()

_session_local = thread_local()

# ─── Mevzuat Türleri ──────────────────────────────────────────────────────────

MEVZUAT_TURLERI: dict[int, dict] = {
    # API'de geçerli tür kodları (test edildi — doğru kayıt sayıları döndürüyor)
    # MevzuatTur=0 + GenelArama=True → 18,819 benzersiz doküman; row['mevzuatTur'] ile dinamik gruplama
    1:  {"ad": "Kanun",                          "slug": "kanun",                  "etl_kategori": "kanun"},
    2:  {"ad": "Tüzük",                           "slug": "tuzuk",                  "etl_kategori": "tuzuk"},
    3:  {"ad": "Yönetmelik",                      "slug": "yonetmelik",             "etl_kategori": "yonetmelik"},
    4:  {"ad": "Kanun Hükmünde Kararname",        "slug": "khk",                    "etl_kategori": "khk"},
    5:  {"ad": "Mülga Kanun",                     "slug": "mulga_kanun",            "etl_kategori": "mulga_kanun"},
    6:  {"ad": "Geçici Tüzük",                    "slug": "gecici_tuzuk",           "etl_kategori": "tuzuk"},
    7:  {"ad": "Kurum ve Kuruluş Yönetmeliği",   "slug": "kurum_yonetmeligi",      "etl_kategori": "yonetmelik"},
    8:  {"ad": "Üniversite Yönetmeliği",          "slug": "universite_yonetmeligi", "etl_kategori": "yonetmelik"},
    9:  {"ad": "Tebliğ",                          "slug": "teblig",                 "etl_kategori": "teblig"},
    10: {"ad": "BKK Yönetmeliği",                 "slug": "bkk_yonetmeligi",        "etl_kategori": "yonetmelik"},
    17: {"ad": "İç Tüzük",                        "slug": "ictuzuk",                "etl_kategori": "tuzuk"},
    19: {"ad": "Cumhurbaşkanlığı Kararnamesi",    "slug": "cbk",                    "etl_kategori": "cbk"},
    20: {"ad": "Cumhurbaşkanı Kararı",            "slug": "cb_karari",              "etl_kategori": "cb_karari"},
    21: {"ad": "Cumhurbaşkanlığı Yönetmeliği",   "slug": "cby",                    "etl_kategori": "yonetmelik"},
    22: {"ad": "Cumhurbaşkanlığı Genelgesi",      "slug": "cb_genelge",             "etl_kategori": "genelge"},
}

# slug → tur_kodu reverse lookup (bilgi amaçlı, artık --tur argümanı yok)
SLUG_TO_KOD: dict[str, int] = {v["slug"]: k for k, v in MEVZUAT_TURLERI.items()}

# DataTables sütun tanımları — sunucu bu isimleri render için kullanır
_DT_COLUMNS = [
    "mevzuatNo",
    "mevAdi",
    "mevzuatTur",
    "mevzuatTertip",
    "resmiGazeteTarihi",
    "resmiGazeteSayisi",
    "kabulTarih",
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

    def deregister(self, doc_id: str, digest: str):
        """Registry'den kayıt sil — rename hatası sonrası rollback için."""
        with self.lock:
            if self.doc_index.get(doc_id) == digest:
                del self.doc_index[doc_id]
            if digest in self.data and self.data[digest]["doc_id"] == doc_id:
                del self.data[digest]

    def check_part_and_register(
        self, part_path: Path, final_path: Path, doc_id: str, tur: str, digest: str
    ) -> str | None:
        """
        Hash streaming sırasında hesaplandı — ayrıca dosya okumaya gerek yok.
        Duplicate ise orijinal yolu döndür (çağıran .part'ı siler).
        Duplicate değilse final_path'i registry'e yazar; çağıran rename eder.
        """
        snapshot = None
        with self.lock:
            if digest in self.data and self.data[digest]["doc_id"] != doc_id:
                return self.data[digest]["path"]
            old_digest = self.doc_index.get(doc_id)
            if old_digest and old_digest != digest and old_digest in self.data:
                del self.data[old_digest]
            # final_path henüz diskte yok (rename öncesi) — size/mtime None
            self.data[digest]      = {"doc_id": doc_id, "path": str(final_path),
                                      "tur": tur, "size": None, "mtime": None}
            self.doc_index[doc_id] = digest
            if len(self.data) % 10 == 0:
                snapshot = (dict(self.data), dict(self.doc_index))
        if snapshot:
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"version": 3, "algo": "sha256",
                     "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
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
    Genel indirme ilerleme durumunu takip eder.

    İki ayrı sayı:
      listed_count    — API'den kaç doküman listelendi (gerçek evren)
      downloaded_ok   — bu run'da kaç yeni dosya indirildi

    Tür bazında:
      tur_stats[slug] → {listed, ok, skip, duplicate, no_file, failed, byte}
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
            "tamamlandi":     False,
            "listed_count":   0,    # API'den listelenen toplam dok
            "downloaded_ok":  0,    # bu run'da indirilen yeni dok
            "toplam_byte":    0,
            "tur_stats":      {},   # tur_slug → {listed, ok, skip, duplicate, no_file, failed, byte}
            "baslangic":      datetime.now().isoformat(),
            "son_guncelleme": None,
        }

    def _save(self):
        self.data["son_guncelleme"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)

    def tamamlandi_mi(self) -> bool:
        return bool(self.data.get("tamamlandi", False))

    def guncelle(self, listed_count: int, tur_stats: dict, toplam_byte: int, tamamlandi: bool = False):
        """
        listed_count : API'den toplam kaç doküman geldi
        tur_stats    : {tur_slug → {listed, ok, skip, duplicate, no_file, failed, byte}}
        """
        with self.lock:
            self.data["listed_count"]  = listed_count
            self.data["downloaded_ok"] = sum(v.get("ok", 0) for v in tur_stats.values())
            self.data["toplam_byte"]   = toplam_byte
            self.data["tur_stats"]     = tur_stats
            self.data["tamamlandi"]    = tamamlandi
            self._save()

    @property
    def stats(self) -> dict:
        return {
            "listed":    self.data.get("listed_count",  0),
            "ok":        self.data.get("downloaded_ok", 0),
            "mb":        round(self.data["toplam_byte"] / 1024 / 1024, 1),
            "tamamlandi": self.data.get("tamamlandi", False),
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


# Browse sayfasındaki linkleri yakalar — iki pattern:
#   1. MevzuatMetin doğrudan dosya: href="...MevzuatMetin/...pdf|doc"
#   2. GeneratePdf on-the-fly PDF:  href="...GeneratePdf?..."
BROWSE_LINK_RE = re.compile(
    r'href=["\']([^"\']*MevzuatMetin[^"\']+\.(pdf|doc))["\']',
    re.IGNORECASE,
)
GENERATE_PDF_RE = re.compile(
    r'href=["\']([^"\']*GeneratePdf[^"\']*)["\']',
    re.IGNORECASE,
)


def fetch_browse_links(session: requests.Session, browse_url: str) -> list[tuple[str, str]]:
    """
    Browse sayfasını çek, PDF/DOC indirme linklerini döndür.
    Returns: [(url, ext), ...] — ext "pdf" veya "doc"

    Öncelik sırası:
      1. MevzuatMetin doğrudan dosya linkleri (PDF veya DOC)
      2. GeneratePdf linkleri — sadece doğrudan link bulunamazsa denenir
    """
    if not browse_url:
        return []
    try:
        r = session.get(browse_url, timeout=REQUEST_TIMEOUT)
        if r.status_code != 200:
            return []
        links: list[tuple[str, str]] = []

        # 1. MevzuatMetin doğrudan dosya linkleri
        for href, ext in BROWSE_LINK_RE.findall(r.text):
            if not href.startswith("http"):
                href = BASE_URL + href
            links.append((href, ext.lower()))

        # 2. GeneratePdf — sadece doğrudan link bulunamazsa (on-the-fly PDF)
        if not links:
            for href in GENERATE_PDF_RE.findall(r.text):
                if not href.startswith("http"):
                    href = BASE_URL + href
                links.append((href, "pdf"))

        return links
    except Exception:
        return []


def classify_fetch_failure(response: requests.Response | None, first_bytes: bytes | None = None) -> str:
    """
    HTTP response veya içerik bazında başarısızlık nedenini sınıflandır.

    Dönen status değerleri:
      "no_file"          — HTTP 404 (belge gerçekten mevcut değil)
      "request_failed"   — ağ hatası / timeout; tüm retry'ler tükendi, yanıt yok
      "maintenance"      — bakım/geçici kapatma sayfası
      "html_error"       — HTML hata/yönlendirme sayfası (200 ama içerik HTML)
      "blocked"          — 429 / rate-limit / geçici blok
      "invalid_response" — bozuk/boş içerik, beklenmedik format
    """
    if response is None:
        return "request_failed"  # ağ/timeout exhausted — 404 değil

    sc = response.status_code
    if sc == 404:
        return "no_file"
    if sc == 503:
        return "maintenance"
    if sc == 429:
        return "blocked"
    if sc in (500, 502, 504):
        return "invalid_response"

    # 200 ama içerik HTML
    if first_bytes is not None:
        stripped = first_bytes.lstrip(b"\xef\xbb\xbf\xff\xfe\xfe\xff\r\n ")
        if stripped[:1] == b"<":
            text = first_bytes[:500].decode("utf-8", errors="replace").lower()
            if "bakım" in text or "bakim" in text or "maintenance" in text or "hizmet dışı" in text:
                return "maintenance"
            return "html_error"
        if len(first_bytes) == 0:
            return "invalid_response"

    return "invalid_response"


def validate_doc(data: bytes) -> bool:
    """DOC/DOCX/RTF magic byte kontrolü — HTML hata sayfasını filtrele.
    Geçerli formatlar:
      PK\\x03\\x04  → DOCX/ZIP
      \\xd0\\xcf\\x11\\xe0 → OLE2 (eski .doc)
      {\\rt  → RTF
    HTML (<, \\r\\n<, \\xff\\xfe< BOM) → geçersiz
    """
    if len(data) < 4:
        return False
    # HTML başlangıçları
    stripped = data.lstrip(b"\xef\xbb\xbf\xff\xfe\xfe\xff\r\n ")  # BOM + whitespace
    if stripped[:1] == b"<":
        return False
    # Geçerli binary formatlar
    magic = data[:4]
    return (
        magic[:2] == b"PK"              # DOCX/ZIP
        or magic == b"\xd0\xcf\x11\xe0"  # OLE2 .doc
        or magic[:4] == b"{\\rt"         # RTF
        or magic[:4] == b"{\rt"
    )


def tur_slug_for(tur_kodu: int) -> str:
    """
    tur_kodu için slug döndür.
    Bilinmeyen kodlar (6, 17, 24, 25 vb.) → "diger_tur{tur_kodu}" olarak fallback.
    """
    info = MEVZUAT_TURLERI.get(tur_kodu)
    if info:
        return info["slug"]
    return f"diger_tur{tur_kodu}"


def tur_adi_for(tur_kodu: int) -> str:
    """tur_kodu için Türkçe ad. Bilinmeyenler → 'Bilinmeyen Tür {tur_kodu}'."""
    info = MEVZUAT_TURLERI.get(tur_kodu)
    if info:
        return info["ad"]
    return f"Bilinmeyen Tur {tur_kodu}"


# ─── HTTP ─────────────────────────────────────────────────────────────────────

def build_session(warmup: bool = True) -> requests.Session:
    """HTTP session oluştur.

    warmup=True : Ana sayfa GET → session cookie al (DataTables POST için).
    warmup=False: PDF indiren inner worker thread'ler için — ek GET gereksiz.

    Not: mevzuat.gov.tr DataTables API'si JSON body + session cookie ile çalışır.
    Anti-forgery token gerekmez; MevzuatTur=0 + GenelArama=True tüm dokümanları döndürür.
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
    if warmup:
        try:
            s.get(BASE_URL + "/", timeout=20)
        except Exception:
            pass
    return s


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
            if attempt > 1:
                time.sleep(random.uniform(delay_min * 2, delay_max * 2))
            else:
                time.sleep(random.uniform(0.05, 0.2))  # ilk istekte hafif jitter
            r = session.get(url, timeout=REQUEST_TIMEOUT, stream=stream)
            if r.status_code == 200:
                return r
            elif r.status_code == 404:
                return r  # caller'a 404 döner; None sadece ağ/timeout tükenmesi demek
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
    body: dict,
    delay_min: float = DELAY_MIN,
    delay_max: float = DELAY_MAX,
) -> requests.Response | None:
    """Rate limiting + retry ile HTTP POST (JSON body)."""
    for attempt in range(1, MAX_RETRY + 1):
        try:
            if attempt > 1:
                time.sleep(random.uniform(delay_min * 2, delay_max * 2))
            else:
                time.sleep(random.uniform(0.05, 0.2))  # ilk istekte hafif jitter
            r = session.post(url, json=body, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                return r
            elif r.status_code in (400, 403):
                return r  # caller 400 gelirse bağlantıyı yeniler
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

def build_dt_body(start: int, length: int, draw: int = 1) -> dict:
    """
    mevzuat.gov.tr DataTables JSON request body — tüm dokümanlar sorgusu.

    API detayları (bundle.min.js'den tersine mühendislik):
      - Content-Type: application/json
      - parameters.MevzuatTur: 0  (tüm türler — GenelArama=True ile birlikte çalışır)
      - parameters.GenelArama: True  (tüm mevzuatı listele, tek sorguda 18,819 benzersiz dok)
      - Anti-forgery token gerekmiyor

    Eski yöntemde her tür ayrı sorgulanıyor, 27,864 naive toplam 9,045 overlap/duplicate
    oluşturuyordu. Bu yöntemle tek sorguda 18,819 benzersiz doküman elde edilir.
    """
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
            "MevzuatTur":    0,       # 0 → tüm türler
            "GenelArama":    True,    # True → genel listeleme modu
        },
    }


def fetch_all_doc_list(session: requests.Session) -> list[dict]:
    """
    DataTables API'yi paginate ederek tüm 18,819 dokümanı tek sorguda çek.
    MevzuatTur=0, GenelArama=True parametreleri kullanılır.

    Her satırdaki row['mevzuatTur'] gerçek tür kodunu verir — bu kod
    gruplamada ve out_dir seçiminde kullanılır.

    JSON body ile çalışır — anti-forgery token gerekmez.
    400/403 gelirse session'ı yenileyip 1 kez tekrar dener.

    Returns: [{doc_id, mevzuat_no, mevzuat_tertip, mevzuat_adi, tur_kodu,
               sorgu_tur_kodu, rg_tarihi, rg_sayisi, kabul_tarihi, pdf_url}]
    """
    docs  = []
    start = 0
    draw  = 1
    total = None

    while True:
        # Sayfalama gecikmesi — 18,819 dok = 95 sayfa ardışık POST.
        # Sunucu ~37. sayfada (7400) HTML döndürüyor → session expire sinyali.
        # Her 10 sayfada bir ekstra 3-5s bekleme + her sayfada 0.8-1.5s ile çözülüyor.
        if start > 0:
            page_num = start // PAGE_SIZE
            if page_num % 10 == 0:
                time.sleep(random.uniform(3.0, 5.0))   # her 10 sayfada uzun mola
            else:
                time.sleep(random.uniform(0.8, 1.5))   # normal sayfalama aralığı
        else:
            time.sleep(random.uniform(0.1, 0.3))

        body = build_dt_body(start, PAGE_SIZE, draw)
        r    = safe_post(session, DATATABLE_URL, body)

        if r is None:
            logger.error(f"  [GENEL] API yanıt vermedi (start={start})")
            break

        # 400/403: oturum yenile ve bir kez tekrar dene
        if r.status_code in (400, 403):
            logger.info(f"  [GENEL] HTTP {r.status_code}, session yenileniyor...")
            try:
                session.get(BASE_URL + "/", timeout=20)
            except Exception:
                pass
            draw += 1
            body = build_dt_body(start, PAGE_SIZE, draw)
            r    = safe_post(session, DATATABLE_URL, body)
            if r is None or r.status_code != 200:
                logger.error(f"  [GENEL] Session yenilemesi sonrası da başarısız")
                return []

        try:
            payload = r.json()
        except Exception as e:
            logger.warning(
                f"  [GENEL] JSON parse hatası (start={start}): {e} "
                f"| ilk 200 char: {r.text[:200]}"
            )
            # Sunucu HTML döndürdü — artan beklemeyle 3 kez retry
            recovered = False
            for retry_n in range(1, 4):
                wait = 10 * retry_n
                logger.info(f"  [GENEL] Session yenileniyor, {wait}s bekleniyor (retry {retry_n}/3)...")
                try:
                    time.sleep(wait)
                    session.get(BASE_URL + "/", timeout=20)
                except Exception:
                    pass
                draw += 1
                body = build_dt_body(start, PAGE_SIZE, draw)
                r2 = safe_post(session, DATATABLE_URL, body)
                if r2 is None:
                    continue
                try:
                    payload = r2.json()
                    recovered = True
                    logger.info(f"  [GENEL] Recovery başarılı (retry {retry_n})")
                    break
                except Exception:
                    continue
            if not recovered:
                logger.error(f"  [GENEL] 3 retry sonrası da JSON hatası — listeleme durduruluyor")
                break

        if total is None:
            total = payload.get("recordsTotal", 0)
            logger.info(f"  [GENEL] Toplam {total} doküman bulundu (GenelArama=True)")

        batch = payload.get("data", [])
        if not batch:
            break

        for row in batch:
            # API response field adları camelCase (bundle.js'den doğrulandı)
            no     = str(row.get("mevzuatNo",   "")).strip()
            tertip = str(row.get("mevzuatTertip", "5")).strip()
            adi    = str(row.get("mevAdi",       "")).strip()

            if not no:
                continue

            # row['mevzuatTur'] gerçek tür kodunu taşır — bu değer gruplama için kullanılır.
            # sorgu_tur_kodu=0 (GenelArama) — debug/audit için saklanır.
            _tur_raw = row.get("mevzuatTur")
            if _tur_raw is None:
                continue          # mevzuatTur null — veri anomalisi, atla
            row_tur = int(_tur_raw)

            doc_id   = f"{row_tur}.{tertip}.{no}"
            _url_raw = row.get("url")
            url_str  = str(_url_raw).strip() if _url_raw else ""

            # API 'url' alanı tür'e göre farklı anlam taşır:
            #   • Tur 22 (CB Genelgesi) gibi bazı türler → tam PDF/DOC linki
            #     örn: "https://.../MevzuatMetin/CumhurbaskanligiGenelgeleri/20260203-2.pdf"
            #   • Tur 7/9 gibi çoğu tür → relative browse sayfası URL'i
            #     örn: "mevzuat?MevzuatNo=8846&MevzuatTur=9&MevzuatTertip=5"
            #   • Bazı tur 7 satırları → null
            #
            # direct_url : doğrudan indirilebilir dosya linki (varsa)
            # browse_url : browse sayfası; gerçek linki buradan çekeriz
            _DIRECT_EXT_RE = re.compile(r'\.(pdf|doc)$', re.IGNORECASE)
            if url_str and url_str.lower().startswith("http") and _DIRECT_EXT_RE.search(url_str):
                direct_url    = url_str
                browse_url_val = BROWSE_URL_FMT.format(tur=row_tur, tertip=tertip, no=no)
            elif url_str and url_str.lower().startswith("http"):
                direct_url    = ""
                browse_url_val = url_str   # tam URL — olduğu gibi kullan
            elif url_str:
                direct_url    = ""
                browse_url_val = BASE_URL + "/" + url_str   # relative → tam yap
            else:
                direct_url    = ""
                browse_url_val = BROWSE_URL_FMT.format(tur=row_tur, tertip=tertip, no=no)

            docs.append({
                "doc_id":         doc_id,
                "mevzuat_no":     no,
                "mevzuat_tertip": tertip,
                "mevzuat_adi":    adi,
                "tur_kodu":       row_tur,
                "sorgu_tur_kodu": 0,   # hangi sorgudan geldiği — GenelArama=True → 0
                "rg_tarihi":      parse_date_dmY(str(row.get("resmiGazeteTarihi", ""))),
                "rg_sayisi":      str(row.get("resmiGazeteSayisi", "")).strip(),
                "kabul_tarihi":   parse_date_dmY(str(row.get("kabulTarih", ""))),
                "pdf_url":        PDF_URL_FMT.format(tur=row_tur, tertip=tertip, no=no),
                "direct_url":     direct_url,    # API'den gelen tam dosya URL'i (tur 22 vb.)
                "browse_url":     browse_url_val,
            })

        start += len(batch)
        draw  += 1

        if start % 1000 == 0 or start >= (total or 0):
            logger.info(f"  [GENEL] {start}/{total} listelendi...")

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
    Hash eşleşirse indirilmez (skip).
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
    pdf_path  = out_dir / f"{tur}_{tertip}_{no}.pdf"
    doc_path  = out_dir / f"{tur}_{tertip}_{no}.doc"
    meta_path = out_dir / f"meta_{tur}_{tertip}_{no}.json"

    # Mevcut dosya varsa hash kontrolü
    for existing_path in (pdf_path, doc_path):
        if existing_path.exists():
            if not hash_registry.has_changed(existing_path, doc_id):
                return {"doc_id": doc_id, "status": "skip", "format": existing_path.suffix[1:],
                        "path": str(existing_path), "bytes": 0}
            break  # değişmiş → yeniden indir

    pdf_url = doc["pdf_url"]

    fmt         = None
    out_path    = None
    part        = None
    total_bytes = 0
    digest      = None
    _last_r     = None        # son HTTP response — failure sınıflandırması için
    _last_first_bytes: bytes | None = None

    def _stream(
        response: requests.Response,
        dest: Path,
        check_pdf: bool,
        validate_fn=None,
    ) -> tuple[int, str] | None:
        """Response'u parçalı yaz, SHA-256'yı aynı anda hesapla.
        check_pdf=True  → %PDF magic byte kontrolü
        validate_fn     → özel format doğrulama (örn. validate_doc)
        İlk chunk kontrolü başarısız olursa None döner.
        Returns (total_bytes, hex_digest) veya None."""
        nonlocal _last_first_bytes
        h       = hashlib.sha256()
        total   = 0
        first   = True
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(dest, "wb") as fh:
                for chunk in response.iter_content(chunk_size=65536):
                    if not chunk:
                        continue
                    if first:
                        first = False
                        _last_first_bytes = chunk[:512]
                        if check_pdf and not validate_pdf(chunk):
                            return None
                        if validate_fn and not validate_fn(chunk):
                            return None
                    fh.write(chunk)
                    h.update(chunk)
                    total += len(chunk)
        except Exception:
            dest.unlink(missing_ok=True)
            raise
        if total == 0:
            dest.unlink(missing_ok=True)
            return None
        return total, h.hexdigest()

    # PDF dene
    r = safe_get(session, pdf_url, stream=True)
    _last_r = r
    if r is not None and r.status_code == 200:
        part = Path(str(pdf_path) + ".part")
        result = _stream(r, part, check_pdf=True)
        if result is not None:
            total_bytes, digest = result
            fmt      = "pdf"
            out_path = pdf_path
        else:
            part.unlink(missing_ok=True)
            part = None

    # PDF yoksa .doc dene
    if out_path is None:
        doc_url = DOC_URL_FMT.format(tur=tur, tertip=tertip, no=no)
        r2 = safe_get(session, doc_url, stream=True)
        _last_r = r2
        if r2 is not None and r2.status_code == 200:
            part = Path(str(doc_path) + ".part")
            result = _stream(r2, part, check_pdf=False, validate_fn=validate_doc)
            if result is not None:
                total_bytes, digest = result
                fmt      = "doc"
                out_path = doc_path
            else:
                part.unlink(missing_ok=True)
                part = None

    # API direct_url — tur 22 (CB Genelgesi) gibi türlerde 'url' alanı
    # doğrudan PDF/DOC linki taşır; PDF_URL_FMT formatından farklı subfolder kullanır.
    if out_path is None and doc.get("direct_url"):
        d_url = doc["direct_url"]
        d_ext_m = re.search(r'\.(pdf|doc)$', d_url, re.IGNORECASE)
        d_ext   = d_ext_m.group(1).lower() if d_ext_m else "pdf"
        d_path  = pdf_path if d_ext == "pdf" else doc_path
        d_part  = Path(str(d_path) + ".part")
        r_d = safe_get(session, d_url, stream=True)
        _last_r = r_d
        if r_d is not None and r_d.status_code == 200:
            result = _stream(r_d, d_part, check_pdf=(d_ext == "pdf"),
                             validate_fn=None if d_ext == "pdf" else validate_doc)
            if result is not None:
                total_bytes, digest = result
                fmt      = d_ext
                out_path = d_path
                part     = d_part
            else:
                d_part.unlink(missing_ok=True)

    # Browse page fallback — bazı belgeler (eski Tebliğ vb.) farklı subfolder'da saklanır.
    # Örn: /MevzuatMetin/9.5.8846.pdf yerine /MevzuatMetin/yonetmelik/9.5.8846.pdf
    # Doğrudan URL başarısız olunca browse sayfasından gerçek indirme linkini çekiyoruz.
    if out_path is None:
        for bl_url, bl_ext in fetch_browse_links(session, doc.get("browse_url", "")):
            bl_path = pdf_path if bl_ext == "pdf" else doc_path
            bl_part = Path(str(bl_path) + ".part")
            r_bl = safe_get(session, bl_url, stream=True)
            if r_bl is None or r_bl.status_code != 200:
                continue
            check_pdf_bl   = (bl_ext == "pdf")
            validate_fn_bl = None if check_pdf_bl else validate_doc
            result = _stream(r_bl, bl_part, check_pdf=check_pdf_bl, validate_fn=validate_fn_bl)
            if result is not None:
                total_bytes, digest = result
                fmt      = bl_ext
                out_path = bl_path
                part     = bl_part
                break
            bl_part.unlink(missing_ok=True)

    if out_path is None:
        fail_status = classify_fetch_failure(_last_r, _last_first_bytes)
        logger.warning(f"  {fail_status}: {doc_id}")
        return {"doc_id": doc_id, "status": fail_status, "format": "-", "path": "", "bytes": 0}

    # Duplicate kontrolü — rename'den ÖNCE, disk israfı olmaz
    orig_path = hash_registry.check_part_and_register(part, out_path, doc_id, tur_slug, digest)
    if orig_path:
        logger.debug(f"  Duplicate: {doc_id} → {orig_path}")
        part.unlink(missing_ok=True)
        # Meta JSON yaz — farklı doc_id ama aynı içerik; downstream ETL doc_id'yi görmeli
        _meta_dup = {
            "doc_id":         doc_id,
            "tur_kodu":       tur,
            "tur_adi":        tur_adi_for(tur),
            "tur_slug":       tur_slug,
            "mevzuat_no":     no,
            "mevzuat_tertip": tertip,
            "mevzuat_adi":    doc["mevzuat_adi"],
            "rg_tarihi":      doc.get("rg_tarihi"),
            "rg_sayisi":      doc.get("rg_sayisi"),
            "kabul_tarihi":   doc.get("kabul_tarihi"),
            "format":         fmt,
            "pdf_url":        pdf_url,
            "boyut_byte":     total_bytes,
            "indirme_tarihi": datetime.now().isoformat(),
            "duplicate_of":   orig_path,
        }
        _mp = Path(str(meta_path) + ".part")
        try:
            _mp.write_text(json.dumps(_meta_dup, ensure_ascii=False, indent=2), "utf-8")
            _mp.replace(meta_path)
        except Exception:
            _mp.unlink(missing_ok=True)
        return {"doc_id": doc_id, "status": "duplicate", "format": fmt, "path": orig_path, "bytes": 0}

    # Not duplicate — atomik rename
    try:
        part.replace(out_path)
    except Exception as e:
        logger.warning(f"  Rename hatası {doc_id}: {e}")
        part.unlink(missing_ok=True)
        hash_registry.deregister(doc_id, digest)   # registry rollback
        return {"doc_id": doc_id, "status": "write_error", "format": fmt, "path": "", "bytes": 0}

    # Metadata — atomik yazım
    meta = {
        "doc_id":         doc_id,
        "tur_kodu":       tur,
        "tur_adi":        tur_adi_for(tur),
        "tur_slug":       tur_slug,
        "mevzuat_no":     no,
        "mevzuat_tertip": tertip,
        "mevzuat_adi":    doc["mevzuat_adi"],
        "rg_tarihi":      doc.get("rg_tarihi"),
        "rg_sayisi":      doc.get("rg_sayisi"),
        "kabul_tarihi":   doc.get("kabul_tarihi"),
        "format":         fmt,
        "pdf_url":        pdf_url,
        "boyut_byte":     total_bytes,
        "indirme_tarihi": datetime.now().isoformat(),
    }
    meta_part = Path(str(meta_path) + ".part")
    try:
        meta_part.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
        meta_part.replace(meta_path)
    except Exception as e:
        logger.warning(f"  Meta yazma hatası {doc_id}: {e}")
        meta_part.unlink(missing_ok=True)

    return {
        "doc_id": doc_id,
        "status": "ok",
        "format": fmt,
        "path":   str(out_path),
        "bytes":  total_bytes,
    }


# ─── Ana İşleyici ─────────────────────────────────────────────────────────────

def isle_tumu(
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    removed_registry: RemovedDocsRegistry,
    dry_run: bool = False,
    doc_workers: int = DOC_WORKERS,
) -> dict:
    """
    Tüm mevzuat dokümanlarını tek sorguda (MevzuatTur=0, GenelArama=True) çek.

    Akış:
      1. fetch_all_doc_list() → taze liste (her run'da çekilir, TTL yok)
      2. Eski manifest varsa diff için okunur (removed/restored tespiti)
      3. Manifest her run sonunda atomik güncellenir
      4. row['mevzuatTur'] koduna göre gruplama → doğru dizine
      5. ThreadPoolExecutor(doc_workers) ile paralel PDF indirme
      6. Checkpoint: listed_count + tur bazlı {listed, ok, skip, dup, no_file, ...}
    """
    session = build_session(warmup=True)

    # ── Listeleme ──────────────────────────────────────────────────────────────
    logger.info("[GENEL] Tüm mevzuat listesi çekiliyor (MevzuatTur=0, GenelArama=True)...")
    fresh_docs = fetch_all_doc_list(session)

    if not fresh_docs:
        logger.warning("[GENEL] Hiç doküman bulunamadı — indirme iptal.")
        return {"doc_count": 0, "ok": 0, "skip": 0, "fail": 0}

    logger.info(f"[GENEL] {len(fresh_docs)} doküman listelendi, türlere göre gruplandırılıyor...")

    # ── Türlere göre gruplama ─────────────────────────────────────────────────
    # {tur_kodu: [doc, ...]}
    tur_gruplari: dict[int, list[dict]] = {}
    for doc in fresh_docs:
        kodu = doc["tur_kodu"]
        tur_gruplari.setdefault(kodu, []).append(doc)

    logger.info(f"[GENEL] {len(tur_gruplari)} farklı tür kodu tespit edildi:")
    for kodu, grup in sorted(tur_gruplari.items()):
        logger.info(f"  [{kodu:2d}] {tur_adi_for(kodu):<45} {len(grup):5d} dok → {tur_slug_for(kodu)}/")

    # ── Her tür için dizin + manifest ─────────────────────────────────────────
    # Manifest: indirme öncesi yazılır; removed/restored tespiti burada yapılır.
    tur_doc_map: dict[int, list[dict]] = {}   # indirilecek dokümanlar (manifest'ten sonra)

    for tur_kodu, grup_docs in sorted(tur_gruplari.items()):
        slug     = tur_slug_for(tur_kodu)
        adi      = tur_adi_for(tur_kodu)
        tur_dir  = DATA_DIR / slug
        tur_dir.mkdir(parents=True, exist_ok=True)

        manifest_path = tur_dir / "manifest.json"

        # Eski manifest varsa diff için oku (removed/restored tespiti) — TTL yok
        old_docs = None
        if manifest_path.exists():
            try:
                cached   = json.loads(manifest_path.read_text("utf-8"))
                old_docs = cached.get("docs", [])
                logger.info(f"  [{tur_kodu:2d}] {adi} — eski manifest: {len(old_docs)} dok (diff için okundu)")
            except Exception:
                old_docs = None

        # Removed / restored tespiti
        old_ids   = {d["doc_id"] for d in (old_docs or [])}
        fresh_ids = {d["doc_id"] for d in grup_docs}
        fresh_map = {d["doc_id"]: d for d in grup_docs}

        silinen = old_ids - fresh_ids
        if silinen:
            old_map = {d["doc_id"]: d for d in (old_docs or [])}
            for sid in silinen:
                d = old_map.get(sid, {})
                removed_registry.record_removed(sid, slug, adi, d.get("mevzuat_adi", ""))
                logger.info(f"  ⚠ Manifeste artık yok: {sid} ({adi})")

        geri_gelenler = fresh_ids & {
            did for did, state in removed_registry.state.items() if state == "removed"
        }
        for gid in geri_gelenler:
            d = fresh_map.get(gid, {})
            removed_registry.record_restored(gid, slug, adi, d.get("mevzuat_adi", ""))
            logger.info(f"  ✓ Daha önce silinen döndü: {gid} ({adi})")

        # Manifest atomik yazım
        if not dry_run:
            manifest_data = {
                "tur_kodu":     tur_kodu,
                "tur_adi":      adi,
                "tur_slug":     slug,
                "docs":         grup_docs,
                "cekme_tarihi": datetime.now().isoformat(),
            }
            manifest_tmp = Path(str(manifest_path) + ".tmp")
            manifest_tmp.write_text(
                json.dumps(manifest_data, ensure_ascii=False, indent=2), "utf-8"
            )
            manifest_tmp.replace(manifest_path)

        tur_doc_map[tur_kodu] = grup_docs

    # ── PDF'leri paralel indir (tüm türler birlikte) ──────────────────────────
    # Tüm dokümanlar single pool'a verilir; out_dir doc['tur_kodu']'ndan dinamik belirlenir.
    # Granüler status kategorileri
    _STATUS_KEYS = ["ok", "skip", "duplicate", "no_file", "request_failed",
                    "maintenance", "html_error", "blocked", "invalid_response",
                    "failed", "write_error", "dry_run"]

    sonuclar: dict[str, int] = {k: 0 for k in _STATUS_KEYS}
    toplam_byte  = 0
    sonuc_lock   = Lock()

    # Tür bazlı sayaçlar — listed ayrıca tutulur
    tur_sayaclar: dict[int, dict] = {
        kodu: {"listed": len(docs), **{k: 0 for k in _STATUS_KEYS}, "byte": 0}
        for kodu, docs in tur_doc_map.items()
    }

    # Tüm dokümanları düz liste hâline getir (tur_kodu→out_dir bilgisiyle)
    tum_docs = []
    for tur_kodu, grup_docs in tur_doc_map.items():
        slug    = tur_slug_for(tur_kodu)
        out_dir = DATA_DIR / slug
        for doc in grup_docs:
            tum_docs.append((doc, out_dir, slug))

    toplam = len(tum_docs)
    logger.info(f"[GENEL] {toplam} doküman indiriliyor ({doc_workers} paralel worker)...")

    def _indir(gorev: tuple) -> tuple:
        doc, out_dir, slug = gorev
        try:
            s = get_thread_session()
            sonuc = download_doc(s, doc, out_dir, hash_registry, slug, dry_run=dry_run)
        except Exception as e:
            logger.error(f"  İç hata {doc.get('doc_id', '?')}: {e}")
            sonuc = {"doc_id": doc.get("doc_id", "?"), "status": "failed",
                     "format": "?", "path": "", "bytes": 0}
        return sonuc, doc["tur_kodu"]

    with ThreadPoolExecutor(max_workers=doc_workers) as pool:
        futures = {pool.submit(_indir, gorev): gorev for gorev in tum_docs}
        for i, future in enumerate(as_completed(futures), 1):
            try:
                sonuc, tur_kodu = future.result()
            except Exception as e:
                logger.error(f"  Future hatası: {e}")
                sonuc    = {"status": "failed", "bytes": 0}
                tur_kodu = 0
            status = sonuc.get("status", "failed")
            with sonuc_lock:
                if status in sonuclar:
                    sonuclar[status] += 1
                else:
                    sonuclar["failed"] += 1
                toplam_byte += sonuc.get("bytes", 0)
                if tur_kodu in tur_sayaclar:
                    tc = tur_sayaclar[tur_kodu]
                    if status in tc:
                        tc[status] += 1
                    else:
                        tc["failed"] += 1
                    tc["byte"] += sonuc.get("bytes", 0)

            if i % 100 == 0:
                logger.info(
                    f"  [{i}/{toplam}] toplam — "
                    f"ok:{sonuclar['ok']} skip:{sonuclar['skip']} "
                    f"dup:{sonuclar['duplicate']} yok:{sonuclar['no_file']} "
                    f"err:{sonuclar['failed'] + sonuclar['write_error']}"
                )

            if i % FLUSH_EVERY == 0:
                hash_registry.flush()

    # ── Checkpoint güncelle ────────────────────────────────────────────────────
    tur_stats = {}
    for tur_kodu, tc in tur_sayaclar.items():
        slug = tur_slug_for(tur_kodu)
        tur_stats[slug] = {
            "tur_kodu":        tur_kodu,
            "listed":          tc["listed"],
            "ok":              tc["ok"],
            "skip":            tc["skip"],
            "duplicate":       tc["duplicate"],
            "no_file":         tc["no_file"],
            "request_failed":  tc["request_failed"],
            "maintenance":     tc["maintenance"],
            "html_error":      tc["html_error"],
            "blocked":         tc["blocked"],
            "invalid_response": tc["invalid_response"],
            "failed":          tc["failed"] + tc["write_error"],
            "byte":            tc["byte"],
        }

    checkpoint.guncelle(
        listed_count = len(fresh_docs),
        tur_stats    = tur_stats,
        toplam_byte  = toplam_byte,
        tamamlandi   = True,
    )

    mb      = round(toplam_byte / 1024 / 1024, 1)
    err_top = sonuclar["failed"] + sonuclar["write_error"]
    return {
        "doc_count": toplam,
        **sonuclar,
        "fail": err_top,
        "mb":   mb,
        "tur_sayaclar": tur_sayaclar,
    }


# ─── Ana Akış ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Specter.ai — mevzuat.gov.tr Downloader")
    parser.add_argument("--doc-workers",       type=int,   default=DOC_WORKERS,
                        help=f"Paralel PDF indirme thread sayısı (varsayılan {DOC_WORKERS})")
    parser.add_argument("--delay-factor",      type=float, default=1.0,
                        help="Gecikme çarpanı (1.0=normal, 0.8=hızlı)")
    parser.add_argument("--dry-run",           action="store_true",
                        help="İndirmeden listele")
    parser.add_argument("--reset",             action="store_true",
                        help="Checkpoint sıfırla")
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

    logger.info("=" * 65)
    logger.info(f"  Specter.ai — mevzuat.gov.tr Downloader")
    logger.info(f"  Sorgu modu     : MevzuatTur=0, GenelArama=True (18,819 benzersiz dok)")
    logger.info(f"  PDF thread     : {args.doc_workers}")
    logger.info(f"  Gecikme        : liste {DELAY_MIN}-{DELAY_MAX}s  |  PDF {PDF_DELAY_MIN}-{PDF_DELAY_MAX}s"
                + (f"  (factor={args.delay_factor})" if args.delay_factor != 1.0 else ""))
    logger.info(f"  Çıktı dizini   : {DATA_DIR.resolve()}")
    logger.info(f"  Dry-run        : {args.dry_run}")
    logger.info("=" * 65)

    if args.dry_run:
        logger.info("DRY RUN — dokümanlar listeleniyor, indirilmiyor")
        session = build_session(warmup=True)
        docs    = fetch_all_doc_list(session)
        logger.info(f"\nToplam {len(docs)} doküman listelendi")
        # Tür bazlı özet
        tur_sayim: dict[int, int] = {}
        for d in docs:
            tur_sayim[d["tur_kodu"]] = tur_sayim.get(d["tur_kodu"], 0) + 1
        for kodu, sayi in sorted(tur_sayim.items()):
            logger.info(f"  [{kodu:2d}] {tur_adi_for(kodu):<45} {sayi:5d} dok")
        logger.info("\nİlk 5 doküman:")
        for d in docs[:5]:
            logger.info(f"  {d['doc_id']} — {d['mevzuat_adi'][:70]} | RG: {d['rg_tarihi']}")
        return

    sonuc = isle_tumu(
        checkpoint, hash_registry, removed_registry,
        dry_run=args.dry_run,
        doc_workers=args.doc_workers,
    )

    # Garantili son flush
    hash_registry.flush()

    # Konsolide rapor
    logger.info("")
    logger.info("=" * 65)
    logger.info(f"  INDIRME TAMAMLANDI")
    logger.info(f"  Sorgu modu     : MevzuatTur=0, GenelArama=True")
    logger.info(f"  Toplam listelenen: {sonuc.get('doc_count', 0):,}")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  İndirilen (ok)  : {sonuc.get('ok', 0):,}")
    logger.info(f"  Atlanan (skip)  : {sonuc.get('skip', 0):,}")
    logger.info(f"  Duplicate       : {sonuc.get('duplicate', 0):,}")
    logger.info(f"  Dosya yok       : {sonuc.get('no_file', 0):,}")
    logger.info(f"  Ağ/timeout      : {sonuc.get('request_failed', 0):,}")
    logger.info(f"  Bakım           : {sonuc.get('maintenance', 0):,}")
    logger.info(f"  HTML hata       : {sonuc.get('html_error', 0):,}")
    logger.info(f"  Engellendi      : {sonuc.get('blocked', 0):,}")
    logger.info(f"  Geçersiz yanıt  : {sonuc.get('invalid_response', 0):,}")
    logger.info(f"  Toplam boyut    : {sonuc.get('mb', 0):.1f} MB")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  Başarısız       : {sonuc.get('fail', 0):,}")
    if removed_registry.removed_count:
        logger.info(f"  Silinen dok.    : {removed_registry.removed_count} (arşivde)")
    if removed_registry.restored_count:
        logger.info(f"  Geri dönen      : {removed_registry.restored_count}")
    logger.info(f"  ─────────────────────────────────────────")

    # Tür bazlı özet
    tur_sayaclar = sonuc.get("tur_sayaclar", {})
    for tur_kodu, tc in sorted(tur_sayaclar.items()):
        adi   = tur_adi_for(tur_kodu)
        slug  = tur_slug_for(tur_kodu)
        nf_s  = f" yok:{tc.get('no_file', 0)}" if tc.get("no_file") else ""
        dup_s = f" dup:{tc.get('duplicate', 0)}" if tc.get("duplicate") else ""
        logger.info(
            f"  [{tur_kodu:2d}] {adi:<40} "
            f"ok:{tc.get('ok', 0):5d} skip:{tc.get('skip', 0):5d}{dup_s}{nf_s}  → {slug}/"
        )
    logger.info("=" * 65)


if __name__ == "__main__":
    main()
