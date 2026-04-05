"""
Specter.ai — KMS Mevzuat Downloader
=====================================
kurumlar_mevzuatli.json içindeki 201 kurumun tüm mevzuat
dokümanlarını kms.kaysis.gov.tr'den PDF olarak indirir.

Yapı:
  data/raw/mevzuat/{kurum_slug}/{doc_id}.pdf        ← PDF dosyası
  data/raw/mevzuat/{kurum_slug}/meta_{doc_id}.json  ← Metadata

Checkpoint:
  data/raw/.checkpoint.json  ← İndirilenler kaydedilir, kesintide devam

Kullanım:
  python mevzuat_downloader.py                    # Tümünü indir
  python mevzuat_downloader.py --limit 5          # İlk 5 kurum (test)
  python mevzuat_downloader.py --kurum 24301050   # Tek kurum
  python mevzuat_downloader.py --workers 3        # Paralel iş parçacığı
  python mevzuat_downloader.py --dry-run          # Sadece liste, indirme yok
"""

import re
import json
import sys
import logging
import argparse
import random
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock, local as thread_local
from datetime import timedelta

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    CoverageReport as CoreCoverageReport,
    HashRegistry as CoreHashRegistry,
    atomic_append_jsonl,
    atomic_write_json,
    build_manifest_index,
    build_session as core_build_session,
    ensure_jsonl_artifact,
    request_with_retry,
    setup_logger,
    write_json_artifact,
    write_run_summary,
)

# ─── Konfigürasyon ────────────────────────────────────────────────────────────

BASE_KMS         = "https://kms.kaysis.gov.tr"
KURUM_URL        = BASE_KMS + "/Home/Kurum/{kurum_id}"
DOC_URL          = BASE_KMS + "/Home/Goster/{doc_id}"

KURUMLAR_FILE      = "config/kurumlar_mevzuatli.json"
DETSIS_MASTER_FILE = Path("config/detsis_master_kurumlar.json")
DETSIS_STATUS_FILE = Path("config/detsis_mevzuat_durumu.json")
DATA_DIR           = Path("data/raw/mevzuat")
CHECKPOINT_FILE    = Path("data/registry/.checkpoint_kms.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_kms.json")
REMOVED_DOCS_FILE  = Path("data/registry/removed_docs.jsonl")
COVERAGE_REPORT_FILE = Path("data/registry/kms_coverage_report.json")
LOG_FILE           = "logs/scrapers/kms_mevzuat.log"

# Rate limiting — --delay-factor ile çarpılabilir
DELAY_MIN        = 0.3    # saniye — liste sayfası için  (was 0.4)
DELAY_MAX        = 0.6    #                              (was 0.9)
PDF_DELAY_MIN    = 0.1    # PDF indirme için             (was 0.2)
PDF_DELAY_MAX    = 0.35   #                              (was 0.6)

# İç paralellizm — --doc-workers ile override edilir
DOC_WORKERS      = 4      # kurum başına eş zamanlı indirme (varsayılan)
_session_local   = thread_local()  # thread-local session

REQUEST_TIMEOUT  = 30
MAX_RETRY        = 3

# Norm türü eşlemesi (KMS H3 başlığı → ETL doc_type tag)
KATEGORI_MAP = {
    "tüzük":                        "tuzuk",
    "bakanlar kurulu yönetmeliği":  "bky",
    "cumhurbaşkanlığı yönetmeliği": "cby",
    "kurum yönetmeliği":            "yonetmelik",
    "yönetmelik":                   "yonetmelik",
    "tebliğ":                       "teblig",
    "genelge":                      "genelge",
    "yönerge":                      "yonerge",
    "talimat":                      "talimat",
    "iş emri":                      "talimat",
    "kurul kararı":                 "kurul_karari",
    "komisyon kararı":              "kurul_karari",
    "sözleşme":                     "sozlesme",
    "protokol":                     "sozlesme",
    "genel yazı":                   "genel_yazi",
    "kanun":                        "kanun",
    "cumhurbaşkanlığı kararnamesi": "cbk",
    "kanun hükmünde kararname":     "khk",
}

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

    Startup'ta JSONL dosyası okunur, her doc_id için son event state tutulur:
      self.state = {doc_id: "removed" | "restored"}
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
        """Lock içinde çağrılmalı.

        JSONL append crash-safety notu:
        Süreç tam yazım sırasında düşerse son satır bozulabilir ("yarım satır").
        Bu durum _load() içindeki try/except json.loads() tarafından otomatik
        atlanır — bir sonraki run'da aynı event yeniden yazılır (self-healing).
        JSONL formatı bu riski doğal olarak tolere eder.
        """
        atomic_append_jsonl(self.path, entry)

    def record_removed(self, doc_id: str, kurum_id: str, kurum_adi: str, baslik: str):
        """Manifesten kalkan dokümanı kaydet. Zaten 'removed' kayıtlıysa tekrar yazmaz."""
        with self.lock:
            if self.state.get(doc_id) == "removed":
                return  # duplicate — zaten kayıtlı
            self._append({
                "event":     "removed",
                "doc_id":    doc_id,
                "kurum_id":  kurum_id,
                "kurum_adi": kurum_adi,
                "baslik":    baslik,
                "timestamp": datetime.now().isoformat(),
            })
            self.state[doc_id] = "removed"

    def record_restored(self, doc_id: str, kurum_id: str, kurum_adi: str, baslik: str):
        """Daha önce removed olan ama tekrar manifest'e giren dokümanı kaydet."""
        with self.lock:
            if self.state.get(doc_id) != "removed":
                return  # zaten restored veya hiç removed değildi
            self._append({
                "event":     "restored",
                "doc_id":    doc_id,
                "kurum_id":  kurum_id,
                "kurum_adi": kurum_adi,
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


# ─── Loglama ──────────────────────────────────────────────────────────────────

def setup_logging():
    setup_logger(
        "mevzuat_dl",
        log_file=LOG_FILE,
        level=logging.INFO,
    )

logger = logging.getLogger("mevzuat_dl")

# ─── Yardımcı Fonksiyonlar ────────────────────────────────────────────────────

def slugify(text: str) -> str:
    """Kurum adından dosya sistemi güvenli klasör adı üret."""
    tr_map = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
    text = text.translate(tr_map).lower()
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"[^\w\s-]", "", text)
    text = re.sub(r"[\s_-]+", "_", text)
    return text.strip("_")[:60]


def build_kurumlar_from_detsis(master_path: Path, status_path: Path) -> list[dict]:
    master = json.loads(Path(master_path).read_text(encoding="utf-8"))
    status = json.loads(Path(status_path).read_text(encoding="utf-8"))
    kurumlar: list[dict] = []
    for kurum_id, item in status.items():
        if not item.get("mevzuat_var"):
            continue
        meta = master.get(str(kurum_id)) or master.get(int(kurum_id)) or {}
        kurumlar.append(
            {
                "kaysis_id": str(kurum_id),
                "name": meta.get("birimAdi") or meta.get("kurum_adi") or str(kurum_id),
                "mevzuat_count": int(item.get("mevzuat_row_count", 0)),
                "source": "detsis_fallback",
            }
        )
    kurumlar.sort(key=lambda item: (item["name"], item["kaysis_id"]))
    return kurumlar


def load_kurumlar(path: Path | str = KURUMLAR_FILE) -> list[dict]:
    kurumlar_path = Path(path)
    if kurumlar_path.exists():
        return json.loads(kurumlar_path.read_text(encoding="utf-8"))

    if DETSIS_MASTER_FILE.exists() and DETSIS_STATUS_FILE.exists():
        kurumlar = build_kurumlar_from_detsis(DETSIS_MASTER_FILE, DETSIS_STATUS_FILE)
        kurumlar_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(kurumlar_path, kurumlar)
        logger.warning(
            "KMS kurum listesi eksikti; %s ve %s kullanilarak %s yeniden uretildi.",
            DETSIS_MASTER_FILE,
            DETSIS_STATUS_FILE,
            kurumlar_path,
        )
        return kurumlar

    raise FileNotFoundError(
        "Gerekli kurum listesi bulunamadi: "
        f"{kurumlar_path}. Cozum: {DETSIS_MASTER_FILE} + {DETSIS_STATUS_FILE} uret "
        "veya tools/kaysis_mevzuat_filter.py ile canonical listeyi yeniden olustur."
    )


def detect_kategori(h3_text: str) -> str:
    """H3 başlığından norm kategorisini tespit et."""
    temiz = re.sub(r"\d+$", "", h3_text).strip().lower()
    for anahtar, deger in KATEGORI_MAP.items():
        if anahtar in temiz:
            return deger
    return "diger"


def parse_rg_info(metin: str) -> tuple[str | None, str | None]:
    """
    'Resmi Gazete: 08.05.2024 - 32540' formatından tarih ve sayıyı çıkar.
    Returns: (rg_tarih, rg_sayi)
    """
    m = re.search(
        r"[Rr]esmi\s+[Gg]azete\s*[:\-]\s*(\d{1,2}[./]\d{1,2}[./]\d{4})\s*[-–]\s*(\d+)",
        metin
    )
    if m:
        tarih_raw = m.group(1).replace("/", ".")
        # DD.MM.YYYY → YYYY-MM-DD
        try:
            parts = tarih_raw.split(".")
            if len(parts) == 3:
                rg_tarih = f"{parts[2]}-{parts[1].zfill(2)}-{parts[0].zfill(2)}"
            else:
                rg_tarih = tarih_raw
        except Exception:
            rg_tarih = tarih_raw
        return rg_tarih, m.group(2)
    return None, None


def parse_mevzuat_no(badge_text: str) -> str | None:
    """
    '4/12578' formatından mevzuat numarasını çıkar.
    Bu genellikle tüzük numarası veya eski kanun no içindir.
    """
    m = re.match(r"(\d+/\d+)", badge_text.strip())
    return m.group(1) if m else None


# ─── HTTP Yardımcıları ─────────────────────────────────────────────────────────

def get_thread_session() -> requests.Session:
    """Her inner worker thread için tek bir session oluşturur (tekrar kullanır).
    warmup=False — sadece doküman fetch ediyor, kurum listesi sayfasına gitmez.
    """
    if not hasattr(_session_local, "session"):
        _session_local.session = build_session(warmup=False)
    return _session_local.session


def build_session(warmup: bool = True) -> requests.Session:
    """HTTP session oluştur.

    warmup=True  (varsayılan): KMS ana sayfasına GET atarak cookie al.
                               Manifest/kurum listesi çeken session'lar için.
    warmup=False: Warmup GET atma. Inner worker thread'ler için — zaten
                  cookie yönetimi yok, ekstra HTTP isteğinden kaçın.
    """
    return core_build_session(
        base_url=BASE_KMS,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": BASE_KMS + "/",
        },
        warmup=warmup,
        warmup_timeout=15,
        pool_connections=10,
        pool_maxsize=20,
    )


def safe_get(
    session: requests.Session,
    url: str,
    delay_min: float = DELAY_MIN,
    delay_max: float = DELAY_MAX,
    stream: bool = False
) -> requests.Response | None:
    """Rate limiting + retry ile HTTP GET."""
    if delay_max > 0:
        time.sleep(random.uniform(delay_min, delay_max))
    try:
        response = request_with_retry(
            session,
            "GET",
            url,
            timeout=REQUEST_TIMEOUT,
            max_retries=MAX_RETRY,
            backoff_base=5.0,
            retry_message=f"KMS GET {url}",
            acceptable_statuses={200, 404},
            retry_statuses={429, 500, 502, 503, 504},
            stream=stream,
        )
    except requests.RequestException as exc:
        logger.error(f"Başarısız (tüm denemeler tükendi): {url} | {exc}")
        return None
    if response.status_code == 404:
        return None
    return response


# ─── KMS Parse Fonksiyonları ──────────────────────────────────────────────────

def fetch_kurum_doc_list(session: requests.Session, kurum_id: str) -> list[dict]:
    """
    KMS kurum sayfasından tüm doküman meta bilgilerini çek.
    Returns: [{"doc_id", "baslik", "kategori", "rg_tarih", "rg_sayi", "mevzuat_no"}]
    """
    url = KURUM_URL.format(kurum_id=kurum_id)
    r = safe_get(session, url, delay_min=DELAY_MIN, delay_max=DELAY_MAX)
    if r is None:
        return []

    # Windows-1254 encoding — Türkçe karakter sorununu önler
    r.encoding = "windows-1254"
    soup = BeautifulSoup(r.text, "html.parser")

    docs = []
    mevcut_kategori = "diger"

    # Sayfa içinde sırasıyla H3 başlıkları ve trMain satırlarını gez
    # Her H3'ten sonraki satırlar o kategoriye aittir
    for el in soup.find_all(["h3", "tr"]):
        # Kategori başlığı
        if el.name == "h3":
            mevcut_kategori = detect_kategori(el.get_text(strip=True))
            continue

        # Doküman satırı
        if el.name == "tr" and el.get("class") and "trMain" in el.get("class", []):
            link_els = el.find_all("a", href=re.compile(r"/Home/Goster/\d+"))
            if not link_els:
                continue

            # Doc ID
            doc_id_m = re.search(r"/Home/Goster/(\d+)", link_els[0].get("href", ""))
            if not doc_id_m:
                continue
            doc_id = doc_id_m.group(1)

            # Başlık: ikinci link genellikle okunaklı başlık
            baslik = ""
            for lnk in link_els:
                txt = lnk.get_text(strip=True)
                if txt and len(txt) > 5:
                    baslik = txt
                    break

            # Satır tam metni (RG bilgisi için)
            satir_metin = el.get_text(separator=" | ", strip=True)

            # RG bilgisi
            rg_tarih, rg_sayi = parse_rg_info(satir_metin)

            # Mevzuat numarası (tüzük/BKK için)
            badge = el.find("span", class_="badge")
            mevzuat_no = parse_mevzuat_no(badge.get_text()) if badge else None

            docs.append({
                "doc_id":      doc_id,
                "baslik":      baslik,
                "kategori":    mevcut_kategori,
                "rg_tarih":    rg_tarih,
                "rg_sayi":     rg_sayi,
                "mevzuat_no":  mevzuat_no,
                "kms_url":     DOC_URL.format(doc_id=doc_id),
            })

    return docs


# ─── İndirme Fonksiyonları ────────────────────────────────────────────────────

def extract_text_from_word_html(html_bytes: bytes) -> str:
    """
    Word'den dönüştürülmüş HTML'den temiz düz metin çıkar.
    Boş paragrafları ve gereksiz boşlukları temizler.
    """
    soup = BeautifulSoup(html_bytes.decode("windows-1254", errors="replace"), "html.parser")

    # Script ve style etiketlerini kaldır
    for tag in soup(["script", "style", "head"]):
        tag.decompose()

    # Body içeriğini al
    body = soup.find("body")
    if not body:
        body = soup

    # Paragrafları satır satır al, boşlukları temizle
    satirlar = []
    for el in body.find_all(["p", "div", "td", "li", "h1", "h2", "h3", "h4"]):
        metin = el.get_text(separator=" ", strip=True)
        if metin and len(metin) > 1:
            satirlar.append(metin)

    # Tekrar eden satırları temizle, birleştir
    temiz = []
    for s in satirlar:
        if not temiz or s != temiz[-1]:
            temiz.append(s)

    return "\n".join(temiz)


def is_manifest_fresh(fetched_at_iso: str, ttl_days: int) -> bool:
    """TTL=0 ise her zaman refresh. Diğer değerlerde saat bazında freshness kontrolü."""
    if ttl_days <= 0:
        return False
    try:
        fetched_at = datetime.fromisoformat(fetched_at_iso)
    except Exception:
        return False
    return (datetime.now() - fetched_at) <= timedelta(days=ttl_days)


def download_doc(
    session: requests.Session,
    doc: dict,
    kurum_dir: Path,
    hash_registry: "HashRegistry",
    dry_run: bool = False
) -> dict:
    """
    Tek bir dokümanı indir ve kaydet.
    PDF → .pdf olarak sakla.
    HTML (Word export) → .txt olarak sakla (HTML kaydedilmez).
    Returns: {"doc_id", "status", "format", "path", "bytes"}
    status değerleri: ok | skip | duplicate | failed | write_error | empty_html | unknown_type
    """
    doc_id    = doc["doc_id"]
    meta_path = kurum_dir / f"meta_{doc_id}.json"
    existing_path = None
    url       = DOC_URL.format(doc_id=doc_id)

    # Zaten indirilmiş mi? Hash ile içerik değişikliği kontrolü.
    for ext in (".pdf", ".txt", ".doc", ".rtf", ".docx"):
        existing = kurum_dir / f"{doc_id}{ext}"
        if existing.exists() and existing.stat().st_size > 0:
            existing_path = existing
            break

    if dry_run:
        return {"doc_id": doc_id, "status": "dry_run", "format": "?", "path": "", "bytes": 0}

    r = safe_get(session, url, delay_min=PDF_DELAY_MIN, delay_max=PDF_DELAY_MAX, stream=True)

    if r is None:
        return {"doc_id": doc_id, "status": "failed", "format": "?", "path": "", "bytes": 0}

    content_type = r.headers.get("content-type", "").lower()

    # ─── PDF ─────────────────────────────────────────────────────────────────
    if "pdf" in content_type or "octet-stream" in content_type:
        out_path  = kurum_dir / f"{doc_id}.pdf"
        part_path = kurum_dir / f"{doc_id}.pdf.part"
        toplam_byte = 0
        try:
            # Fix 1: Atomik yazım — önce .part dosyasına yaz
            with open(part_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
                        toplam_byte += len(chunk)
        except Exception as e:
            logger.error(f"PDF yazma hatası {doc_id}: {e}")
            if part_path.exists():
                part_path.unlink()
            return {"doc_id": doc_id, "status": "write_error", "format": "pdf", "path": "", "bytes": 0}

        # Fix 4: PDF header doğrulama — %PDF ile başlamalı
        with open(part_path, "rb") as f:
            header = f.read(4)
        if header != b"%PDF":
            alt_ext = None
            alt_fmt = None
            if header == b"PK\x03\x04":
                alt_ext = ".docx"
                alt_fmt = "docx"
            elif header.startswith(b"{\\rt"):
                alt_ext = ".rtf"
                alt_fmt = "rtf"
            elif header == b"\xd0\xcf\x11\xe0":
                # OLE2 compound document — eski .doc formatı
                alt_ext = ".doc"
                alt_fmt = "doc"

            if alt_ext is None:
                logger.warning(f"PDF değil (header={header!r}): {doc_id}")
                part_path.unlink()
                return {"doc_id": doc_id, "status": "unknown_type", "format": "?", "path": "", "bytes": 0}

            logger.info(f"PDF yerine {alt_fmt.upper()} kaydediliyor (header={header!r}): {doc_id}")
            alt_out_path = kurum_dir / f"{doc_id}{alt_ext}"
            alt_part_path = kurum_dir / f"{doc_id}{alt_ext}.part"
            if alt_part_path.exists():
                alt_part_path.unlink()
            part_path.replace(alt_part_path)
            out_path = alt_out_path
            part_path = alt_part_path

        # Fix 1: Atomik rename — hash + rename
        remote_hash = hash_registry.compute(part_path)
        known_hash = hash_registry.get_known_hash(doc_id)
        if existing_path and known_hash == remote_hash:
            part_path.unlink()
            return {
                "doc_id": doc_id, "status": "skip",
                "format": out_path.suffix[1:], "path": str(existing_path),
                "bytes": existing_path.stat().st_size
            }

        kurum_slug = kurum_dir.name
        if existing_path and existing_path != out_path and existing_path.exists():
            existing_path.unlink()
        register_result = hash_registry.check_and_register(part_path, doc_id, kurum_slug)
        if register_result["status"] == "duplicate":
            orig = register_result["existing_path"]
            logger.debug(f"Duplicate PDF {doc_id} → orijinal: {orig}")
            part_path.unlink()
            return {"doc_id": doc_id, "status": "duplicate", "format": out_path.suffix[1:], "path": orig, "bytes": toplam_byte}
        part_path.replace(out_path)  # replace() hedef varsa üzerine yazar (Windows safe)

        fmt = out_path.suffix[1:]

    # ─── HTML (Word Export) → TXT ─────────────────────────────────────────────
    elif "html" in content_type:
        raw_bytes = r.content
        toplam_byte = len(raw_bytes)

        # Çok küçükse muhtemelen hata sayfası
        if toplam_byte < 1000:
            return {"doc_id": doc_id, "status": "empty_html", "format": "txt", "path": "", "bytes": 0}

        # Ham HTML kaydetmek yerine direkt düz metin çıkar — tek dosya standardı
        try:
            metin = extract_text_from_word_html(raw_bytes)
        except Exception as e:
            logger.warning(f"Metin çıkarma hatası {doc_id}: {e}")
            return {"doc_id": doc_id, "status": "write_error", "format": "txt", "path": "", "bytes": 0}

        if not metin.strip():
            return {"doc_id": doc_id, "status": "empty_html", "format": "txt", "path": "", "bytes": 0}

        out_path  = kurum_dir / f"{doc_id}.txt"
        part_path = kurum_dir / f"{doc_id}.txt.part"
        try:
            part_path.write_text(metin, encoding="utf-8")
        except Exception as e:
            logger.error(f"TXT yazma hatası {doc_id}: {e}")
            if part_path.exists():
                part_path.unlink()
            return {"doc_id": doc_id, "status": "write_error", "format": "txt", "path": "", "bytes": 0}

        remote_hash = hash_registry.compute(part_path)
        known_hash = hash_registry.get_known_hash(doc_id)
        if existing_path and known_hash == remote_hash:
            part_path.unlink()
            return {
                "doc_id": doc_id, "status": "skip",
                "format": "txt", "path": str(existing_path),
                "bytes": existing_path.stat().st_size
            }
        kurum_slug = kurum_dir.name
        if existing_path and existing_path != out_path and existing_path.exists():
            existing_path.unlink()
        register_result = hash_registry.check_and_register(part_path, doc_id, kurum_slug)
        if register_result["status"] == "duplicate":
            orig = register_result["existing_path"]
            logger.debug(f"Duplicate TXT {doc_id} → orijinal: {orig}")
            part_path.unlink()
            return {"doc_id": doc_id, "status": "duplicate", "format": "txt", "path": orig, "bytes": toplam_byte}
        part_path.replace(out_path)

        toplam_byte = out_path.stat().st_size
        fmt = "txt"

    else:
        logger.warning(f"Bilinmeyen content-type={content_type}: {url}")
        return {"doc_id": doc_id, "status": "unknown_type", "format": "?", "path": "", "bytes": 0}

    # Metadata JSON — atomik yazım (.part → rename)
    meta = {
        **doc,
        "format":         fmt,
        "indirme_tarihi": datetime.now().isoformat(),
        "boyut_byte":     toplam_byte,
        "dosya_yolu":     str(out_path),
    }
    try:
        atomic_write_json(meta_path, meta)
    except Exception as e:
        logger.warning(f"Meta yazma hatası {doc_id}: {e}")

    return {
        "doc_id": doc_id, "status": "ok",
        "format": fmt, "path": str(out_path),
        "bytes": toplam_byte
    }


# ─── Hash Registry ────────────────────────────────────────────────────────────

class HashRegistry:
    """Dosya içerik hash'lerini takip eder.

    İki amaç:
      1. Duplicate tespiti  : farklı doc_id, aynı içerik
      2. Değişiklik tespiti : aynı doc_id, farklı içerik (sunucu güncellemesi)

    Format geçmişi:
      v1 — düz dict {md5_hex: meta}               (eski, otomatik migrate)
      v2 — {"by_hash": ..., "by_doc_id": ...}      (MD5, otomatik migrate)
      v3 — {"version": 3, "algo": "sha256", ...}   (SHA-256, güncel)

    v1/v2 → v3 lazy migration: has_changed() çağrısında MD5 hash (32 char)
    tespit edilince mevcut dosya SHA-256 ile yeniden hashlenir, registry
    güncellenir, dosya tekrar indirilmez.
    """

    def __init__(self, path: Path):
        self.path       = path
        self.lock       = Lock()        # dict operasyonları için
        self._file_lock = Lock()        # dosya I/O için — ayrı lock, deadlock yok
        self.data: dict[str, dict] = {}       # hash  → meta
        self.doc_index: dict[str, str] = {}   # doc_id → hash
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text("utf-8"))
            if raw.get("version") == 3:
                # v3 format (SHA-256) — direkt yükle
                self.data      = raw.get("by_hash", {})
                self.doc_index = raw.get("by_doc_id", {})
            elif "by_hash" in raw:
                # v2 format (MD5) — içerik yükle, lazy migration has_changed()'da
                self.data      = raw.get("by_hash", {})
                self.doc_index = raw.get("by_doc_id", {})
            else:
                # v1 format (düz dict MD5) — migrate
                self.data = raw
                self.doc_index = {v["doc_id"]: k for k, v in raw.items() if "doc_id" in v}
        except Exception:
            pass

    def _save(self):
        """Atomik yazım: .tmp dosyasına yaz, sonra replace — crash-safe.
        _file_lock ile serialize edilir → WinError 32/183 olmaz."""
        with self._file_lock:
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"version": 3, "algo": "sha256", "by_hash": self.data, "by_doc_id": self.doc_index},
                    ensure_ascii=False
                ),
                "utf-8"
            )
            tmp.replace(self.path)

    @staticmethod
    def compute(file_path: Path) -> str:
        """SHA-256 hex digest hesapla (64 karakter)."""
        h = hashlib.sha256()
        with open(file_path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()

    def has_changed(self, file_path: Path, doc_id: str) -> bool:
        """Diskteki dosya daha önce kaydettiğimizden farklı mı?
        True  → içerik değişmiş veya hiç kayıt yok → yeniden indir
        False → aynı içerik → skip

        v2→v3 lazy migration:
        Kayıtlı hash MD5 (32 char) ise mevcut dosyayı SHA-256 ile
        yeniden hashle, registry'i güncelle, False döndür (re-download yok).
        """
        if doc_id not in self.doc_index:
            return True  # kayıt yok, güvenli taraf: yeniden indir
        known_hash = self.doc_index[doc_id]

        # v2→v3 lazy migration: MD5=32 hex, SHA-256=64 hex
        if len(known_hash) == 32:
            new_hash = self.compute(file_path)
            try:
                st = file_path.stat()
                new_meta = {"doc_id": doc_id, "path": str(file_path), "kurum": "",
                            "size": st.st_size, "mtime": st.st_mtime}
            except OSError:
                new_meta = {"doc_id": doc_id, "path": str(file_path), "kurum": ""}
            with self.lock:
                old_meta = self.data.pop(known_hash, new_meta)
                old_meta.update({"size": new_meta.get("size"), "mtime": new_meta.get("mtime")})
                self.data[new_hash]    = old_meta
                self.doc_index[doc_id] = new_hash
                snapshot = (dict(self.data), dict(self.doc_index))
            with self._file_lock:
                tmp = Path(str(self.path) + ".tmp")
                tmp.write_text(
                    json.dumps(
                        {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                        ensure_ascii=False
                    ),
                    "utf-8"
                )
                tmp.replace(self.path)
            return False  # dosya değişmedi, yalnızca hash algoritması güncellendi

        # ── mtime + size pre-filter (fast path) ────────────────────────────────
        # Dosya boyutu ve değiştirilme zamanı eşleşiyorsa hash hesaplamadan skip.
        # Özellikle 2.+ run'larda büyük I/O tasarrufu (26k dosya × ortalama 200KB).
        meta = self.data.get(known_hash, {})
        if meta.get("size") is not None and meta.get("mtime") is not None:
            try:
                st = file_path.stat()
                if st.st_size == meta["size"] and abs(st.st_mtime - meta["mtime"]) < 1.0:
                    return False  # pre-filter hit — hash hesaplamaya gerek yok
            except OSError:
                pass  # stat alınamazsa hash'e düş

        # ── Hash hesapla (slow path) ─────────────────────────────────────────────
        actual_hash = self.compute(file_path)
        if actual_hash == known_hash:
            # Hash eşleşti: mtime+size cache'le — bir sonraki run pre-filter çalışsın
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

    def get_known_hash(self, doc_id: str) -> str | None:
        return self.doc_index.get(doc_id)

    def check_and_register(self, file_path: Path, doc_id: str, kurum: str) -> str | None:
        """Dosyayı hashle.
        Farklı bir doc_id'nin kopyasıysa o doc'un yolunu döndür (duplicate).
        Yoksa kaydet ve None döndür.
        """
        # compute + stat lock dışında — I/O süresi kilidi tutmamalı
        digest = self.compute(file_path)
        try:
            st      = file_path.stat()
            st_size = st.st_size
            st_mtime= st.st_mtime
        except OSError:
            st_size = st_mtime = None
        snapshot = None
        with self.lock:
            if digest in self.data and self.data[digest]["doc_id"] != doc_id:
                return self.data[digest]["path"]   # duplicate — orijinal yol
            # Aynı doc_id'nin eski hash kaydını temizle (registry şişmesini önler)
            old_digest = self.doc_index.get(doc_id)
            if old_digest and old_digest != digest and old_digest in self.data:
                del self.data[old_digest]
            # size + mtime kaydet → has_changed() pre-filter için
            self.data[digest]      = {"doc_id": doc_id, "path": str(file_path),
                                      "kurum": kurum, "size": st_size, "mtime": st_mtime}
            self.doc_index[doc_id] = digest
            # Fix 7: Her 10 kayıtta snapshot al, lock dışında diske yaz
            if len(self.data) % 10 == 0:
                snapshot = (dict(self.data), dict(self.doc_index))
        # Lock bırakıldıktan sonra atomik yaz (.tmp → replace)
        if snapshot:
            with self._file_lock:
                tmp = Path(str(self.path) + ".tmp")
                tmp.write_text(
                    json.dumps(
                        {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                        ensure_ascii=False
                    ),
                    "utf-8"
                )
                tmp.replace(self.path)
        return None  # yeni veya aynı doc_id'nin güncel hali

    def flush(self):
        """Bekleyen değişiklikleri diske yaz — atomik (.tmp → replace), v3 format."""
        with self.lock:
            snapshot = (dict(self.data), dict(self.doc_index))
        with self._file_lock:
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"version": 3, "algo": "sha256", "by_hash": snapshot[0], "by_doc_id": snapshot[1]},
                    ensure_ascii=False
                ),
                "utf-8"
            )
            tmp.replace(self.path)


# ─── Checkpoint Yönetimi ──────────────────────────────────────────────────────

class Checkpoint:
    """
    Run istatistiklerini ve kurum durumunu izler.

    ÖNEMLİ NOT: Bu sınıf artık kurum bazlı atlama (gate) yapmaz.
    Kurum başına dosya atlama kararı hash_registry.has_changed() ile
    dosya bazında alınır. Checkpoint yalnızca istatistik ve loglama
    amaçlıdır — her run tüm kurumları tarar.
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
            "tamamlanan_kurumlar": [],
            "atlanan_kurumlar": [],
            "toplam_dokuman": 0,
            "toplam_byte": 0,
            "baslangic": datetime.now().isoformat(),
            "son_guncelleme": None,
        }

    def _save(self):
        self.data["son_guncelleme"] = datetime.now().isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    def kurum_tamamlandi_mi(self, kurum_id: str) -> bool:
        return kurum_id in self.data["tamamlanan_kurumlar"]

    def kurum_tamamla(self, kurum_id: str, doc_sayisi: int, byte_toplam: int):
        with self.lock:
            if kurum_id not in self.data["tamamlanan_kurumlar"]:
                self.data["tamamlanan_kurumlar"].append(kurum_id)
            self.data["toplam_dokuman"] += doc_sayisi
            self.data["toplam_byte"]    += byte_toplam
            self._save()

    def kurum_atla(self, kurum_id: str, sebep: str):
        with self.lock:
            if not any(k["id"] == kurum_id for k in self.data["atlanan_kurumlar"]):
                self.data["atlanan_kurumlar"].append({"id": kurum_id, "sebep": sebep})
            self._save()

    @property
    def stats(self) -> dict:
        return {
            "tamamlanan": len(self.data["tamamlanan_kurumlar"]),
            "atlanan":    len(self.data["atlanan_kurumlar"]),
            "dokuman":    self.data["toplam_dokuman"],
            "mb":         round(self.data["toplam_byte"] / 1024 / 1024, 1),
        }


class CoverageReport:
    """Kurum bazlı coverage doğrulama raporu üretir."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        self.data = {
            "generated_at": None,
            "summary": {
                "kurum_sayisi": 0,
                "tam_kurum": 0,
                "eksik_kurum": 0,
                "fazla_kurum": 0,
                "bos_parse_kurum": 0,
                "hata_kurum": 0,
                "beklenen_toplam": 0,
                "parse_edilen_toplam": 0,
                "ok_toplam": 0,
                "skip_toplam": 0,
                "duplicate_toplam": 0,
                "fail_toplam": 0,
                "unknown_type_toplam": 0,
            },
            "institutions": [],
        }

    def add(self, entry: dict):
        with self.lock:
            self.data["institutions"].append(entry)

    def finalize(self):
        with self.lock:
            institutions = list(self.data["institutions"])
            summary = self.data["summary"]

            summary["kurum_sayisi"] = len(institutions)
            summary["tam_kurum"] = sum(1 for i in institutions if i["coverage_status"] == "tam")
            summary["eksik_kurum"] = sum(1 for i in institutions if i["coverage_status"] == "eksik")
            summary["fazla_kurum"] = sum(1 for i in institutions if i["coverage_status"] == "fazla")
            summary["bos_parse_kurum"] = sum(1 for i in institutions if i["coverage_status"] == "bos_parse")
            summary["hata_kurum"] = sum(1 for i in institutions if i["has_failures"])
            summary["beklenen_toplam"] = sum(i["expected_count"] for i in institutions)
            summary["parse_edilen_toplam"] = sum(i["parsed_count"] for i in institutions)
            summary["ok_toplam"] = sum(i["ok"] for i in institutions)
            summary["skip_toplam"] = sum(i["skip"] for i in institutions)
            summary["duplicate_toplam"] = sum(i["duplicate"] for i in institutions)
            summary["fail_toplam"] = sum(i["fail"] for i in institutions)
            summary["unknown_type_toplam"] = sum(i["unknown_type"] for i in institutions)
            self.data["generated_at"] = datetime.now().isoformat()

            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = Path(str(self.path) + ".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), "utf-8")
            tmp.replace(self.path)


# Core-backed migration adapters. Keep scraper-specific output schema stable.
HashRegistry = CoreHashRegistry


class RunStats:
    """Kurum bazli run istatistiklerini tutar."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        self.data = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                return json.loads(self.path.read_text("utf-8"))
            except Exception:
                pass
        return {
            "tamamlanan_kurumlar": [],
            "atlanan_kurumlar": [],
            "toplam_dokuman": 0,
            "toplam_byte": 0,
            "baslangic": datetime.now().isoformat(),
            "son_guncelleme": None,
        }

    def _save(self):
        self.data["son_guncelleme"] = datetime.now().isoformat()
        atomic_write_json(self.path, self.data)

    def kurum_tamamla(self, kurum_id: str, doc_sayisi: int, byte_toplam: int):
        with self.lock:
            if kurum_id not in self.data["tamamlanan_kurumlar"]:
                self.data["tamamlanan_kurumlar"].append(kurum_id)
            self.data["toplam_dokuman"] += doc_sayisi
            self.data["toplam_byte"] += byte_toplam
            self._save()

    def kurum_atla(self, kurum_id: str, sebep: str):
        with self.lock:
            if not any(k["id"] == kurum_id for k in self.data["atlanan_kurumlar"]):
                self.data["atlanan_kurumlar"].append({"id": kurum_id, "sebep": sebep})
            self._save()

    @property
    def stats(self) -> dict:
        return {
            "tamamlanan": len(self.data["tamamlanan_kurumlar"]),
            "atlanan": len(self.data["atlanan_kurumlar"]),
            "dokuman": self.data["toplam_dokuman"],
            "mb": round(self.data["toplam_byte"] / 1024 / 1024, 1),
        }


class CoverageReport:
    """Core coverage primitive uzerinden KMS uyumlu rapor uretir."""

    def __init__(self, path: Path):
        self.path = path
        self.report = CoreCoverageReport(path, label="institutions")

    def add(self, entry: dict):
        self.report.add(
            {
                "source_key": entry["kurum_id"],
                "source_label": entry["kurum_adi"],
                "expected_count": entry["expected_count"],
                "parsed_count": entry["parsed_count"],
                "ok": entry.get("ok", 0),
                "skip": entry.get("skip", 0),
                "duplicate": entry.get("duplicate", 0),
                "fail": entry.get("fail", 0),
                "unknown_type": entry.get("unknown_type", 0),
                "has_failures": entry.get("has_failures", False),
                "coverage_status": entry.get("coverage_status"),
                "write_error": entry.get("write_error", 0),
                "empty_html": entry.get("empty_html", 0),
                "status_total": entry.get("status_total", 0),
                "delta": entry.get("delta", 0),
            }
        )

    def finalize(self):
        institutions = []
        for entry in self.report.entries():
            item = entry.to_dict()
            item["kurum_id"] = item.pop("source_key")
            item["kurum_adi"] = item.pop("source_label")
            institutions.append(item)

        summary = {
            "kurum_sayisi": len(institutions),
            "tam_kurum": sum(1 for i in institutions if i["coverage_status"] == "tam"),
            "eksik_kurum": sum(1 for i in institutions if i["coverage_status"] == "eksik"),
            "fazla_kurum": sum(1 for i in institutions if i["coverage_status"] == "fazla"),
            "bos_parse_kurum": sum(1 for i in institutions if i["coverage_status"] == "bos_parse"),
            "hata_kurum": sum(1 for i in institutions if i["has_failures"]),
            "beklenen_toplam": sum(i["expected_count"] for i in institutions),
            "parse_edilen_toplam": sum(i["parsed_count"] for i in institutions),
            "ok_toplam": sum(i["ok"] for i in institutions),
            "skip_toplam": sum(i["skip"] for i in institutions),
            "duplicate_toplam": sum(i["duplicate"] for i in institutions),
            "fail_toplam": sum(i["fail"] for i in institutions),
            "unknown_type_toplam": sum(i["unknown_type"] for i in institutions),
        }
        atomic_write_json(
            self.path,
            {
                "generated_at": datetime.now().isoformat(),
                "summary": summary,
                "institutions": institutions,
            },
        )


# ─── Kurum İşleyici ───────────────────────────────────────────────────────────

def isle_kurum(
    kurum: dict,
    checkpoint: RunStats,
    coverage_report: CoverageReport,
    hash_registry: "HashRegistry",
    removed_registry: "RemovedDocsRegistry",
    dry_run: bool = False,
    manifest_ttl_days: int = 0,
    doc_workers: int = DOC_WORKERS,
) -> dict:
    """
    Tek bir kurumun tüm mevzuatını indir.
    Her kurum kendi session'ını oluşturur (thread isolation).
    """
    kurum_id   = kurum["kaysis_id"]
    kurum_adi  = kurum["name"]
    slug       = slugify(kurum_adi)
    kurum_dir  = DATA_DIR / slug
    kurum_dir.mkdir(parents=True, exist_ok=True)
    expected_count = int(kurum.get("mevzuat_count", 0) or 0)

    manifest_path = kurum_dir / "manifest.json"

    # Fix 2: Manifest TTL — N günden eskiyse yeniden çek
    docs = None
    if manifest_path.exists():
        try:
            cached = json.loads(manifest_path.read_text("utf-8"))
            cekme_tarihi = cached.get("cekme_tarihi", "2000-01-01")
            cekme = datetime.fromisoformat(cekme_tarihi)
            yas_saat = round((datetime.now() - cekme).total_seconds() / 3600, 1)
            yas_gun = yas_saat
            if is_manifest_fresh(cekme_tarihi, manifest_ttl_days):
                docs = cached.get("docs")
                logger.info(f"[KURUM] {kurum_adi[:50]} ({kurum_id}) — manifest önbellekten ({len(docs)} dok, {yas_gun}g önce)")
            else:
                # ÖNEMLİ: diff için eski içeriği bellekte tut, SONRA sil.
                # Önce silinirse docs=None kalır ve old_ids boş küme olur →
                # removed/restored tespiti TTL expired senaryosunda çalışmaz.
                docs = cached.get("docs")
                logger.info(f"[KURUM] {kurum_adi[:50]} ({kurum_id}) — manifest {yas_gun}g eski, yenileniyor ({len(docs or [])} eski dok bellekte)")
                manifest_path.unlink()
        except Exception:
            docs = None

    if docs is None:
        logger.info(f"[KURUM] {kurum_adi[:50]} ({kurum_id}) — manifest çekiliyor (beklenen: {kurum['mevzuat_count']})")
        session = build_session()
        fresh_docs = fetch_kurum_doc_list(session, kurum_id)

        if not fresh_docs:
            logger.warning(f"  Doküman bulunamadı: {kurum_id}")
            checkpoint.kurum_atla(kurum_id, "liste_bos")
            coverage_report.add({
                "kurum_id": kurum_id,
                "kurum_adi": kurum_adi,
                "expected_count": expected_count,
                "parsed_count": 0,
                "ok": 0,
                "skip": 0,
                "duplicate": 0,
                "fail": 0,
                "unknown_type": 0,
                "write_error": 0,
                "empty_html": 0,
                "status_total": 0,
                "delta": -expected_count,
                "coverage_status": "bos_parse",
                "has_failures": False,
            })
            return {
                "kurum_id": kurum_id,
                "doc_count": 0,
                "expected_count": expected_count,
                "ok": 0,
                "skip": 0,
                "duplicate": 0,
                "fail": 0,
                "unknown_type": 0,
                "coverage_status": "bos_parse",
            }

        # Fix 5: Atomik manifest yazım — tmp yaz, sonra replace
        if not dry_run:
            manifest_data = {
                "kurum_id":     kurum_id,
                "kurum_adi":    kurum_adi,
                "slug":         slug,
                "docs":         fresh_docs,
                "cekme_tarihi": datetime.now().isoformat(),
            }
            atomic_write_json(manifest_path, manifest_data)

        # Silinen + restore tespiti: eski manifest vs yeni manifest karşılaştır
        old_ids   = {d["doc_id"] for d in (docs or [])}
        fresh_ids = {d["doc_id"] for d in fresh_docs}
        fresh_map = {d["doc_id"]: d for d in fresh_docs}

        # Manifesten kalkan dokümanlar
        silinen = old_ids - fresh_ids
        if silinen:
            old_map = {d["doc_id"]: d for d in (docs or [])}
            for sid in silinen:
                d = old_map.get(sid, {})
                removed_registry.record_removed(sid, kurum_id, kurum_adi, d.get("baslik", ""))
                logger.info(f"  ⚠ Manifeste artık yok (arşivde tutuldu): {sid}")

        # Daha önce removed olan ama tekrar geri gelen dokümanlar
        geri_gelenler = fresh_ids & {
            did for did, state in removed_registry.state.items() if state == "removed"
        }
        if geri_gelenler:
            for gid in geri_gelenler:
                d = fresh_map.get(gid, {})
                removed_registry.record_restored(gid, kurum_id, kurum_adi, d.get("baslik", ""))
                logger.info(f"  ✓ Önceden silinen doküman geri döndü (restored): {gid}")

        docs = fresh_docs
    parsed_count = len(docs)

    # PDF'leri paralel indir (DOC_WORKERS thread, her biri kendi session'ı ile)
    # Fix 4: tüm status sınıfları ayrı sayılıyor
    sonuclar = {
        "ok": 0, "skip": 0, "duplicate": 0,
        "failed": 0, "write_error": 0, "empty_html": 0,
        "unknown_type": 0, "dry_run": 0,
    }
    toplam_byte = 0
    sonuc_lock = Lock()

    def _indir(doc):
        # Fix 6: inner exception hardening
        try:
            s = get_thread_session()
            return download_doc(s, doc, kurum_dir, hash_registry, dry_run=dry_run)
        except Exception as e:
            logger.error(f"  İç hata {doc.get('doc_id','?')}: {e}")
            return {"doc_id": doc.get("doc_id", "?"), "status": "failed", "format": "?", "path": "", "bytes": 0}

    with ThreadPoolExecutor(max_workers=doc_workers) as inner:
        futures = {inner.submit(_indir, doc): doc for doc in docs}
        for i, future in enumerate(as_completed(futures), 1):
            # Fix 6: future exception hardening
            try:
                sonuc = future.result()
            except Exception as e:
                logger.error(f"  Future hatası: {e}")
                sonuc = {"status": "failed", "bytes": 0}
            status = sonuc["status"]
            with sonuc_lock:
                if status in sonuclar:
                    sonuclar[status] += 1
                else:
                    sonuclar["failed"] += 1
                toplam_byte += sonuc.get("bytes", 0)

            if i % 50 == 0:
                logger.info(
                    f"  [{i}/{len(docs)}] {kurum_adi[:40]} — "
                    f"ok:{sonuclar['ok']} skip:{sonuclar['skip']} "
                    f"dup:{sonuclar['duplicate']} err:{sonuclar['failed']+sonuclar['write_error']}"
                )

    checkpoint.kurum_tamamla(kurum_id, sonuclar["ok"], toplam_byte)

    mb      = round(toplam_byte / 1024 / 1024, 1)
    err_top = sonuclar["failed"] + sonuclar["write_error"] + sonuclar["empty_html"] + sonuclar["unknown_type"]
    status_total = sonuclar["ok"] + sonuclar["skip"] + sonuclar["duplicate"] + err_top
    delta = parsed_count - expected_count
    if parsed_count == 0:
        coverage_status = "bos_parse"
    elif delta < 0:
        coverage_status = "eksik"
    elif delta > 0:
        coverage_status = "fazla"
    else:
        coverage_status = "tam"

    coverage_report.add({
        "kurum_id": kurum_id,
        "kurum_adi": kurum_adi,
        "expected_count": expected_count,
        "parsed_count": parsed_count,
        "ok": sonuclar["ok"],
        "skip": sonuclar["skip"],
        "duplicate": sonuclar["duplicate"],
        "fail": err_top,
        "unknown_type": sonuclar["unknown_type"],
        "write_error": sonuclar["write_error"],
        "empty_html": sonuclar["empty_html"],
        "status_total": status_total,
        "delta": delta,
        "coverage_status": coverage_status,
        "has_failures": err_top > 0,
    })

    dup_str = f" dup:{sonuclar['duplicate']}" if sonuclar["duplicate"] else ""
    err_str = f" err:{err_top}" if err_top else ""
    cov_str = f" cov:{parsed_count}/{expected_count}"
    logger.info(
        f"  ✓ {kurum_adi[:50]}: {len(docs)} dok | "
        f"ok:{sonuclar['ok']} skip:{sonuclar['skip']}{dup_str}{err_str} | {mb} MB |{cov_str} [{coverage_status}]"
    )

    return {
        "kurum_id":  kurum_id,
        "doc_count": parsed_count,
        "expected_count": expected_count,
        **sonuclar,
        "fail": err_top,   # geriye dönük uyumluluk için özet
        "mb":   mb,
        "coverage_status": coverage_status,
    }


# ─── Ana Akış ─────────────────────────────────────────────────────────────────

def main():
    run_started_at = datetime.now()
    parser = argparse.ArgumentParser(description="Specter.ai — KMS Mevzuat Downloader")
    parser.add_argument("--limit",   type=int,  default=None,  help="Test için max kurum sayısı")
    parser.add_argument("--kurum",   type=str,  default=None,  help="Tek kurum ID'si")
    parser.add_argument("--workers",           type=int,   default=2,   help="Kurum bazlı paralel thread (varsayılan 2)")
    parser.add_argument("--doc-workers",       type=int,   default=DOC_WORKERS, help=f"Kurum içi doküman thread sayısı (varsayılan {DOC_WORKERS})")
    parser.add_argument("--delay-factor",      type=float, default=1.0, help="Gecikme çarpanı: 0.5 = 2x hızlı, 2.0 = 2x yavaş (varsayılan 1.0)")
    parser.add_argument("--dry-run",           action="store_true",     help="İndirmeden listeyi göster")
    parser.add_argument("--reset",             action="store_true",     help="Checkpoint'i sıfırla")
    parser.add_argument("--manifest-ttl-days", type=int,   default=0,   help="Manifest önbellek süresi (gün). 0 = her çalıştırmada yenile (varsayılan 0)")
    args = parser.parse_args()

    # Delay factor uygula (global constants override)
    if args.delay_factor != 1.0:
        global DELAY_MIN, DELAY_MAX, PDF_DELAY_MIN, PDF_DELAY_MAX
        DELAY_MIN     = round(DELAY_MIN     * args.delay_factor, 3)
        DELAY_MAX     = round(DELAY_MAX     * args.delay_factor, 3)
        PDF_DELAY_MIN = round(PDF_DELAY_MIN * args.delay_factor, 3)
        PDF_DELAY_MAX = round(PDF_DELAY_MAX * args.delay_factor, 3)

    setup_logging()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    REMOVED_DOCS_FILE.parent.mkdir(parents=True, exist_ok=True)

    # Checkpoint
    if args.reset and CHECKPOINT_FILE.exists():
        CHECKPOINT_FILE.unlink()
        logger.info("Checkpoint sıfırlandı.")

    checkpoint        = RunStats(CHECKPOINT_FILE)
    coverage_report   = CoverageReport(COVERAGE_REPORT_FILE)
    hash_registry     = HashRegistry(HASH_REGISTRY_FILE)
    removed_registry  = RemovedDocsRegistry(REMOVED_DOCS_FILE)

    # Kurum listesini yükle
    kurumlar = load_kurumlar(KURUMLAR_FILE)

    # Tek kurum modu
    if args.kurum:
        kurumlar = [k for k in kurumlar if k["kaysis_id"] == args.kurum]
        if not kurumlar:
            logger.error(f"Kurum bulunamadı: {args.kurum}")
            return

    # NOT: Checkpoint artık kurumları atlamak için kullanılmıyor.
    # Her çalıştırmada tüm kurumlar taranır; dosya atlama kararı
    # hash_registry.has_changed() ile dosya bazında verilir.

    # Önceki kesintili run'dan kalan stale .part dosyalarını temizle
    # (rename hataları bunlardan kaynaklanır — Windows WinError 183)
    stale_parts = list(DATA_DIR.rglob("*.part"))
    if stale_parts:
        logger.info(f"  Eski .part dosyaları temizleniyor: {len(stale_parts)} adet")
        for sp in stale_parts:
            try:
                sp.unlink()
            except Exception:
                pass

    if args.limit:
        kurumlar = kurumlar[:args.limit]

    toplam_beklenen = sum(k.get("mevzuat_count", 0) for k in kurumlar)

    dw = args.doc_workers

    logger.info("=" * 65)
    logger.info(f"  Specter.ai — KMS Mevzuat Downloader")
    logger.info(f"  Kurum thread    : {args.workers}  |  Doc thread/kurum: {dw}")
    logger.info(f"  Gecikme         : liste {DELAY_MIN}-{DELAY_MAX}s  |  PDF {PDF_DELAY_MIN}-{PDF_DELAY_MAX}s" +
                (f"  (factor={args.delay_factor})" if args.delay_factor != 1.0 else ""))
    logger.info(f"  İşlenecek kurum : {len(kurumlar)} (gecelik manifest refresh, içerik hash kontrollü)")
    logger.info(f"  Beklenen doküman: ~{toplam_beklenen:,}")
    logger.info(f"  Çıktı dizini    : {DATA_DIR.resolve()}")
    logger.info(f"  Dry-run         : {args.dry_run}")
    logger.info("=" * 65)

    if args.dry_run:
        logger.info("DRY RUN — dokümanlar listeleniyor, indirilmiyor")
        for k in kurumlar[:5]:
            session = build_session()
            docs = fetch_kurum_doc_list(session, k["kaysis_id"])
            logger.info(f"\n{k['name']}: {len(docs)} doküman")
            for d in docs[:3]:
                logger.info(f"  [{d['kategori']}] {d['baslik'][:70]} | RG: {d['rg_tarih']}")
        return

    ttl = args.manifest_ttl_days
    logger.info(f"  Manifest modu   : {'nightly_refresh' if ttl == 0 else f'ttl_{ttl}g'}")

    # Fix 6: Kurum sonuçlarını topla — konsolide rapor için
    kurum_sonuclari = []

    # Ana indirme döngüsü
    # hash_registry.flush() her N kurumda bir çağrılır (her kurumda değil — I/O tasarrufu)
    FLUSH_EVERY = 10

    if args.workers == 1:
        # Seri mod (debug için)
        for i, kurum in enumerate(kurumlar, 1):
            sonuc = isle_kurum(
                kurum,
                checkpoint,
                coverage_report,
                hash_registry,
                removed_registry,
                dry_run=args.dry_run,
                manifest_ttl_days=ttl,
                doc_workers=dw,
            )
            kurum_sonuclari.append(sonuc)
            if i % FLUSH_EVERY == 0:
                hash_registry.flush()
    else:
        # Paralel mod — KMS'e 2-3 eş zamanlı istek makul
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {
                executor.submit(
                    isle_kurum,
                    k,
                    checkpoint,
                    coverage_report,
                    hash_registry,
                    removed_registry,
                    args.dry_run,
                    ttl,
                    dw,
                ): k
                for k in kurumlar
            }
            for i, future in enumerate(as_completed(futures), 1):
                kurum = futures[future]
                try:
                    sonuc = future.result()
                    kurum_sonuclari.append(sonuc)
                except Exception as e:
                    logger.error(f"Thread hatası {kurum['name']}: {e}")
                if i % FLUSH_EVERY == 0:
                    hash_registry.flush()

    # Tüm kurumlar bittikten sonra garantili son flush
    hash_registry.flush()
    coverage_report.finalize()

    # Konsolide rapor — kurum bazlı istatistikler
    toplam_expected    = sum(s.get("expected_count", 0) for s in kurum_sonuclari)
    toplam_parsed      = sum(s.get("doc_count", 0) for s in kurum_sonuclari)
    toplam_ok          = sum(s.get("ok",          0) for s in kurum_sonuclari)
    toplam_skip        = sum(s.get("skip",         0) for s in kurum_sonuclari)
    toplam_dup         = sum(s.get("duplicate",    0) for s in kurum_sonuclari)
    toplam_fail        = sum(s.get("fail",         0) for s in kurum_sonuclari)
    toplam_write_err   = sum(s.get("write_error",  0) for s in kurum_sonuclari)
    toplam_empty_html  = sum(s.get("empty_html",   0) for s in kurum_sonuclari)
    toplam_unk         = sum(s.get("unknown_type", 0) for s in kurum_sonuclari)
    toplam_mb          = sum(s.get("mb",           0) for s in kurum_sonuclari)
    coverage_tam       = sum(1 for s in kurum_sonuclari if s.get("coverage_status") == "tam")
    coverage_eksik     = sum(1 for s in kurum_sonuclari if s.get("coverage_status") == "eksik")
    coverage_fazla     = sum(1 for s in kurum_sonuclari if s.get("coverage_status") == "fazla")
    coverage_bos       = sum(1 for s in kurum_sonuclari if s.get("coverage_status") == "bos_parse")

    stats = checkpoint.stats
    logger.info("")
    logger.info("=" * 65)
    logger.info(f"  ✅ İNDİRME TAMAMLANDI")
    logger.info(f"  İşlenen kurum   : {len(kurum_sonuclari)}")
    logger.info(f"  Atlanan kurum   : {stats['atlanan']}")
    logger.info(f"  Coverage        : parse {toplam_parsed:,} / beklenen {toplam_expected:,}")
    logger.info(f"  Coverage durum  : tam {coverage_tam} | eksik {coverage_eksik} | fazla {coverage_fazla} | bos {coverage_bos}")
    logger.info(f"  Coverage raporu : {COVERAGE_REPORT_FILE}")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  İndirilen (ok)  : {toplam_ok:,}")
    logger.info(f"  Atlanan (skip)  : {toplam_skip:,}")
    logger.info(f"  Duplicate       : {toplam_dup:,}")
    logger.info(f"  Toplam boyut    : {toplam_mb:.1f} MB")
    logger.info(f"  ─────────────────────────────────────────")
    logger.info(f"  Başarısız       : {toplam_fail:,}")
    logger.info(f"  Yazma hatası    : {toplam_write_err:,}")
    logger.info(f"  Boş HTML        : {toplam_empty_html:,}")
    logger.info(f"  Bilinmeyen tip  : {toplam_unk:,}")
    logger.info(f"  ─────────────────────────────────────────")
    if removed_registry.removed_count:
        logger.info(f"  ⚠ Silinen dok.  : {removed_registry.removed_count} (toplam arşivde)")
    if removed_registry.restored_count:
        logger.info(f"  ✓ Geri dönen dok: {removed_registry.restored_count}")
    logger.info(f"  ─────────────────────────────────────────")
    # Hatalı kurumlar
    basarisiz = [s for s in kurum_sonuclari if s.get("fail", 0) > 0]
    if basarisiz:
        logger.info(f"  Hatalı kurumlar ({len(basarisiz)}):")
        for s in sorted(basarisiz, key=lambda x: -x.get("fail", 0))[:10]:
            logger.info(f"    {s['kurum_id']}: {s['fail']} hata")
    logger.info("=" * 65)

    manifest_entries = []
    for manifest_path in sorted(DATA_DIR.glob("*/manifest.json")):
        try:
            payload = json.loads(manifest_path.read_text("utf-8"))
        except Exception:
            continue
        docs = payload.get("documents", payload.get("docs", []))
        manifest_entries.append(
            {
                "unit_key": payload.get("unit_key", payload.get("kurum_id", manifest_path.parent.name)),
                "unit_label": payload.get("unit_label", payload.get("kurum_adi", manifest_path.parent.name)),
                "path": str(manifest_path.relative_to(DATA_DIR)).replace("\\", "/"),
                "document_count": len(docs),
            }
        )

    run_finished_at = datetime.now()
    write_json_artifact(DATA_DIR, "coverage_report.json", source_path=COVERAGE_REPORT_FILE)
    ensure_jsonl_artifact(DATA_DIR, "errors.jsonl")
    ensure_jsonl_artifact(DATA_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        DATA_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="kms",
            manifest_scope="per_source_unit",
            unit_type="institution",
            manifests=manifest_entries,
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        DATA_DIR,
        {
            "source": "kms",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (toplam_fail or toplam_write_err) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"dry_run": args.dry_run, "limit": args.limit, "kurum": args.kurum, "manifest_ttl_days": ttl},
            "scope": {
                "unit_type": "institution",
                "units_total": len(kurumlar),
                "units_processed": len(kurum_sonuclari),
                "units_failed": len(basarisiz),
            },
            "documents": {
                "expected_total": toplam_expected,
                "discovered_total": toplam_parsed,
                "downloaded_ok": toplam_ok,
                "skipped": toplam_skip,
                "duplicates": toplam_dup,
                "failed": toplam_fail + toplam_write_err,
                "bytes_written": int(toplam_mb * 1024 * 1024),
            },
            "coverage": {
                "status_counts": {
                    "tam": coverage_tam,
                    "eksik": coverage_eksik,
                    "fazla": coverage_fazla,
                    "bos_parse": coverage_bos,
                    "hata": len(basarisiz),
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
