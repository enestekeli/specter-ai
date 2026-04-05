"""
Specter.ai — KAYSİS/KMS Kurum Mevzuat Scraper v1.0
=====================================================
Sistem: kms.kaysis.gov.tr (Kamu Mevzuat Sistemi)
Amaç:   Türkiye'deki tüm kamu kurumlarının kurumsal mevzuatlarını (yönetmelik,
        genelge, tebliğ, yönerge, talimatname) çekerek JSON'a kaydetmek.

Mimari (2 Faz):
  FAZ A — Kurum ID Keşfi:
    POST /Home/KurumJsonResult ile tüm alfabe + yaygın ekler üzerinden tarama.
    Çıktı: kaysis_kurumlar.json

  FAZ B — Kurum Mevzuat Çekimi:
    GET /Home/Kurum/{kurumId} → HTML parse → kategorize edilmiş mevzuat.
    Çıktı: kaysis_mevzuat_full.json

Kullanım:
  python kaysis_kurum_scraper.py --mode discover         # Sadece kurum ID keşfi
  python kaysis_kurum_scraper.py --mode scrape           # ID'ler varsa mevzuat çek
  python kaysis_kurum_scraper.py --mode all              # İkisi birden (tam çalıştırma)
  python kaysis_kurum_scraper.py --mode all --limit 20   # İlk 20 kurumla test
  python kaysis_kurum_scraper.py --mode scrape --kurum-id 24301050  # Tek kurum testi
"""

import json
import argparse
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
import sys

import requests
from bs4 import BeautifulSoup

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kaysis_common import (
    build_session as shared_build_session,
    load_json,
    safe_get as shared_safe_get,
    safe_post as shared_safe_post,
    save_json as shared_save_json,
)

# ─── KONFİGÜRASYON ────────────────────────────────────────────────────────────
BASE_URL = "https://kms.kaysis.gov.tr"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
KURUMLAR_FILE = os.path.join(OUTPUT_DIR, "kaysis_kurumlar.json")
MEVZUAT_FILE = os.path.join(OUTPUT_DIR, "kaysis_mevzuat_full.json")
CONFIG_DIR = os.path.normpath(os.path.join(OUTPUT_DIR, "..", "config"))
EDEVLET_FILE = os.path.join(CONFIG_DIR, "edevlet_kurumlar.json")
RECONCILIATION_FILE = os.path.join(CONFIG_DIR, "kaysis_discovery_reconciliation.json")

# Kurum ID keşfinde kullanılacak taban terimler.
# KAYSİS autocomplete minLength=3 istediği için tek harfler kullanılmıyor.
ARAMA_TERIMLERI = [
    "bakanlığı", "genel müd", "başkanlığı", "kurulu", "kurumu",
    "oda", "birlik", "ajans", "üniversite", "yüksek", "daire",
    "müsteşar", "komiser", "enstitü", "merkezi", "idaresi",
    "teşkilat", "vergi", "tapu", "emniyet", "jandarma",
    "çevre", "sanayi", "tarım", "enerji", "rekabet",
]

SESSION_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9",
    "Referer": BASE_URL + "/",
}

REQUEST_DELAY_MIN = 0.4   # saniye — rate-limit önlemi
REQUEST_DELAY_MAX = 1.0
FUZZY_MATCH_THRESHOLD = 0.74


# ─── YARDIMCI FONKSİYONLAR ────────────────────────────────────────────────────

def save_json(path: str, data):
    shared_save_json(path, data, on_save=lambda saved_path: print(f"  [KAYIT] {saved_path}"))


def build_session() -> requests.Session:
    """Cookie ve header yönetimi ile session oluştur."""
    return shared_build_session(
        base_url=BASE_URL,
        headers=SESSION_HEADERS,
        on_warmup_error=lambda exc: print(f"[WARN] Ana sayfa isteği başarısız: {exc}"),
    )


def safe_get(session: requests.Session, url: str, retries: int = 3) -> requests.Response | None:
    """Rate-limit ve retry mekanizmal?? GET."""
    return shared_safe_get(
        session,
        url,
        retries=retries,
        delay_min=REQUEST_DELAY_MIN,
        delay_max=REQUEST_DELAY_MAX,
        timeout=20,
        rate_limit_wait_base=10,
        retry_wait_base=3,
        on_rate_limit=lambda message: print(f"  [RATE LIMIT] {message}"),
        on_http_error=lambda message: print(f"  [WARN] {message}"),
        on_request_error=lambda message: print(f"  [ERR] {message}"),
    )


def safe_post(session: requests.Session, url: str, data: dict | str, retries: int = 3) -> requests.Response | None:
    """Rate-limit ve retry mekanizmal?? POST."""
    return shared_safe_post(
        session,
        url,
        data,
        retries=retries,
        delay_min=REQUEST_DELAY_MIN,
        delay_max=REQUEST_DELAY_MAX,
        timeout=15,
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
        },
        rate_limit_wait_base=10,
        retry_wait_base=3,
        on_rate_limit=lambda message: print(f"  [RATE LIMIT] {message}"),
        on_request_error=lambda message: print(f"  [ERR] {message}"),
    )


def normalize_kurum_adi(name: str) -> str:
    text = name.upper().strip()
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.replace("&", " VE ")
    tr_map = str.maketrans("ÇĞİIÖŞÜÂÊÎÔÛ", "CGIIOSUAEIOU")
    text = text.translate(tr_map)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^A-Z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def tokenize_kurum_adi(name: str) -> set[str]:
    return {tok for tok in normalize_kurum_adi(name).split() if len(tok) > 1}


def load_master_kurumlar() -> list[dict]:
    data = load_json(EDEVLET_FILE, {})
    kurumlar = []
    for kategori, items in data.get("categories", {}).items():
        for item in items:
            kurumlar.append({
                "name": item.get("name", "").strip(),
                "official_site": item.get("official_site", "-"),
                "edevlet_link": item.get("edevlet_link", "-"),
                "category": kategori,
            })
    return kurumlar


def build_search_terms() -> list[str]:
    terms = set()
    for term in ARAMA_TERIMLERI:
        cleaned = term.strip()
        if len(cleaned) >= 3:
            terms.add(cleaned)

    for entry in load_master_kurumlar():
        for token in tokenize_kurum_adi(entry["name"]):
            if len(token) >= 3:
                terms.add(token.lower())

    return sorted(terms)


def find_best_master_match(
    kaysis_name: str,
    master_entries: list[dict],
    used_master_names: set[str],
) -> tuple[dict | None, str | None, float]:
    normalized = normalize_kurum_adi(kaysis_name)
    tokens = tokenize_kurum_adi(kaysis_name)
    best_entry = None
    best_type = None
    best_score = 0.0

    for entry in master_entries:
        master_name = entry["name"]
        if master_name in used_master_names:
            continue

        master_normalized = entry.setdefault("_normalized_name", normalize_kurum_adi(master_name))
        if normalized == master_normalized:
            return entry, "exact", 1.0

        master_tokens = entry.setdefault("_tokens", tokenize_kurum_adi(master_name))
        if not tokens or not master_tokens:
            continue

        overlap = len(tokens & master_tokens)
        union = len(tokens | master_tokens)
        if union == 0 or overlap < 2:
            continue

        score = overlap / union
        is_subset_match = tokens.issubset(master_tokens) or master_tokens.issubset(tokens)
        if (score >= FUZZY_MATCH_THRESHOLD or is_subset_match) and score > best_score:
            best_entry = entry
            best_type = "fuzzy"
            best_score = score

    return best_entry, best_type, best_score


def reconcile_discovery_coverage(kaysis_kurumlar: dict[int, str]) -> dict:
    master_kurumlar = load_master_kurumlar()
    if not master_kurumlar:
        report = {
            "generated_at": datetime.now().isoformat(),
            "master_source_file": EDEVLET_FILE,
            "kaysis_source_file": KURUMLAR_FILE,
            "summary": {
                "master_count": 0,
                "kaysis_count": len(kaysis_kurumlar),
                "matched_count": 0,
                "exact_match_count": 0,
                "fuzzy_match_count": 0,
                "kaysis_only_count": len(kaysis_kurumlar),
                "master_only_count": 0,
                "coverage_ratio": 0.0,
            },
            "matched": [],
            "only_in_kaysis": [
                {"kaysis_id": str(kid), "name": name}
                for kid, name in sorted(kaysis_kurumlar.items(), key=lambda item: item[1])
            ],
            "only_in_master": [],
        }
        save_json(RECONCILIATION_FILE, report)
        return report

    used_master_names: set[str] = set()
    matched = []
    only_in_kaysis = []

    for kurum_id, kaysis_name in sorted(kaysis_kurumlar.items(), key=lambda item: item[1]):
        match, match_type, score = find_best_master_match(kaysis_name, master_kurumlar, used_master_names)
        if match is None:
            only_in_kaysis.append({
                "kaysis_id": str(kurum_id),
                "name": kaysis_name,
                "normalized_name": normalize_kurum_adi(kaysis_name),
            })
            continue

        used_master_names.add(match["name"])
        matched.append({
            "kaysis_id": str(kurum_id),
            "kaysis_name": kaysis_name,
            "kaysis_normalized_name": normalize_kurum_adi(kaysis_name),
            "master_name": match["name"],
            "master_normalized_name": match.get("_normalized_name", normalize_kurum_adi(match["name"])),
            "match_type": match_type,
            "match_score": round(score, 4),
            "official_site": match["official_site"],
            "edevlet_link": match["edevlet_link"],
            "category": match["category"],
        })

    only_in_master = [
        {
            "name": entry["name"],
            "official_site": entry["official_site"],
            "edevlet_link": entry["edevlet_link"],
            "category": entry["category"],
            "normalized_name": entry.get("_normalized_name", normalize_kurum_adi(entry["name"])),
        }
        for entry in master_kurumlar
        if entry["name"] not in used_master_names
    ]

    report = {
        "generated_at": datetime.now().isoformat(),
        "master_source_file": EDEVLET_FILE,
        "kaysis_source_file": KURUMLAR_FILE,
        "summary": {
            "master_count": len(master_kurumlar),
            "kaysis_count": len(kaysis_kurumlar),
            "matched_count": len(matched),
            "exact_match_count": sum(1 for item in matched if item["match_type"] == "exact"),
            "fuzzy_match_count": sum(1 for item in matched if item["match_type"] == "fuzzy"),
            "kaysis_only_count": len(only_in_kaysis),
            "master_only_count": len(only_in_master),
            "coverage_ratio": round(len(matched) / len(master_kurumlar), 4),
        },
        "matched": matched,
        "only_in_kaysis": only_in_kaysis,
        "only_in_master": only_in_master,
    }
    save_json(RECONCILIATION_FILE, report)
    return report


# ─── FAZ A: KURUM ID KEŞFİ ────────────────────────────────────────────────────

def discover_kurum_ids(session: requests.Session) -> dict[int, str]:
    """
    KurumJsonResult API'ye tüm arama terimleriyle POST atarak
    Türkiye'deki tüm KMS kurumlarının ID→İsim haritasını oluşturur.
    """
    endpoint = BASE_URL + "/Home/KurumJsonResult"
    kurumlar: dict[int, str] = load_json(KURUMLAR_FILE, {})
    # JSON'da string key'ler var, int'e çevir
    kurumlar = {int(k): v for k, v in kurumlar.items()} if kurumlar else {}
    search_terms = build_search_terms()

    print(f"\n{'='*60}")
    print("FAZ A — KURUM ID KEŞFİ")
    print(f"Mevcut kurumlar: {len(kurumlar)} | Arama terimi: {len(search_terms)}")
    print(f"{'='*60}")

    for i, term in enumerate(search_terms, 1):
        r = safe_post(session, endpoint, {"id": term})
        if r is None:
            continue
        if not r.text.strip():
            continue
        try:
            items = r.json()
            new_count = 0
            for item in items:
                kid = int(item["id"])
                if kid not in kurumlar:
                    kurumlar[kid] = item["label"]
                    new_count += 1
            if new_count > 0:
                print(f"  [{i:3}/{len(search_terms)}] '{term}' → +{new_count} yeni | Toplam: {len(kurumlar)}")
        except (json.JSONDecodeError, KeyError, TypeError) as e:
            print(f"  [WARN] '{term}' parse hatası: {e}")

    save_json(KURUMLAR_FILE, kurumlar)
    report = reconcile_discovery_coverage(kurumlar)
    print(f"\nDiscovery complete: {len(kurumlar)} kurum -> {KURUMLAR_FILE}")
    print(
        "Discovery coverage"
        f" | matched: {report['summary']['matched_count']}"
        f" | kaysis_only: {report['summary']['kaysis_only_count']}"
        f" | master_only: {report['summary']['master_only_count']}"
        f" | ratio: %{report['summary']['coverage_ratio'] * 100:.1f}"
    )
    print(f"   Report: {RECONCILIATION_FILE}")
    return kurumlar


# ─── FAZ B: KURUM MEVZUAT ÇEKME ──────────────────────────────────────────────

def parse_kurum_page(html: str, kurum_id: int, kurum_adi: str) -> dict:
    """
    /Home/Kurum/{id} sayfasını parse ederek kategorize edilmiş mevzuat listesi döndürür.

    Gerçek DOM Yapısı (analiz edildi):
        <h3>Kurum Yönetmelikleri106</h3>
        ... (kardeş değil, parent panel içinde panel-body var) ...
        <div class="panel-body">
          <table class="table table-striped table-hover">
            <tr class="trMain eClass0">
              <td><div class="row"><div class="col-md-8"><b><a href="/Home/Goster/32911">BAŞLIK</a></b></div></div></td>
              <td>...</td>
            </tr>
          </table>
        </div>

    Strateji: H3'ün parent'ından panel-body'yi → içindeki tabloyu bul.
    """
    soup = BeautifulSoup(html, "html.parser")
    result = {
        "kurum": kurum_adi,
        "kurum_id": kurum_id,
        "kurum_url": f"{BASE_URL}/Home/Kurum/{kurum_id}",
        "cekim_tarihi": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mevzuat": {},
    }

    h3_tags = soup.find_all("h3")
    for h3 in h3_tags:
        raw_text = h3.get_text(strip=True)
        # Sondaki sayıyı kategori adından ayır: "Kurum Genelgeleri98" → "Kurum Genelgeleri"
        kategori = re.sub(r"\d+$", "", raw_text).strip()
        if not kategori or kategori in ("DETAYLI ARAMA", "İletişim Formu", ""):
            continue

        mevzuat_listesi = []

        # H3'ün içinde bulunduğu panel/container'ı bul
        # Gerçek DOM: H3 > div.col-md-11 > a > div.row.panel-title > div.panel-heading > div.panel
        # panel-body'yi bulmak için H3'ten itibaren parent zincirinde "panel" class'lı div'e çık
        container = h3.parent
        panel_div = None
        # Maksimum 8 seviye yukarı çık, "panel" class içeren div'i bul
        for _ in range(8):
            if container is None:
                break
            cls = container.get("class") or []
            cls_str = " ".join(cls)
            # Bootstrap panel div'i: class içinde "panel" geçiyor ve panel-title/panel-body DEĞİL
            if container.name == "div" and "panel" in cls_str and "panel-title" not in cls_str and "panel-body" not in cls_str and "panel-heading" not in cls_str:
                panel_div = container
                break
            container = container.parent

        if panel_div:
            panel_body = panel_div.find("div", class_="panel-body")
            if panel_body:
                table = panel_body.find("table")
                if table:
                    rows = table.find_all("tr", class_=lambda c: c and "trMain" in c)
                    if not rows:
                        rows = table.find_all("tr")
                    for row in rows:
                        entry = _parse_table_row(row)
                        if entry:
                            mevzuat_listesi.append(entry)


        # Fallback: H3'ten sonraki table kardeşini tara (bazı sayfalarda farklı yapı olabilir)
        if not mevzuat_listesi:
            sibling = h3.find_next_sibling()
            depth = 0
            while sibling and depth < 10 and sibling.name not in ("h3", "h2", "h1"):
                if sibling.name == "table":
                    rows = sibling.find_all("tr")
                    for row in rows:
                        entry = _parse_table_row(row)
                        if entry:
                            mevzuat_listesi.append(entry)
                    break
                # Tablonun div içinde sarılmış olabileceği durum
                if hasattr(sibling, "find"):
                    tbl = sibling.find("table")
                    if tbl:
                        rows = tbl.find_all("tr")
                        for row in rows:
                            entry = _parse_table_row(row)
                            if entry:
                                mevzuat_listesi.append(entry)
                        break
                sibling = sibling.find_next_sibling()
                depth += 1

        if mevzuat_listesi:
            result["mevzuat"][kategori] = mevzuat_listesi

    # Son çare: eğer hiç kategori bulunamadıysa, sayfadaki tüm trMain satırlarını al
    if not result["mevzuat"]:
        all_rows = soup.find_all("tr", class_=lambda c: c and "trMain" in c)
        if all_rows:
            uncategorized = []
            for row in all_rows:
                entry = _parse_table_row(row)
                if entry:
                    uncategorized.append(entry)
            if uncategorized:
                result["mevzuat"]["Genel Mevzuat"] = uncategorized

    return result


def _parse_table_row(row) -> dict | None:
    """Tek bir tablo satırından mevzuat bilgisini çıkarır."""
    # Tüm Goster linklerini bul — başlık linki olandır
    goster_links = row.find_all("a", href=lambda h: h and "Goster" in str(h))
    if not goster_links:
        return None

    # Genellikle birden fazla link var (belge no + başlık + ikon); en uzun metni al
    baslik_link = max(goster_links, key=lambda a: len(a.get_text(strip=True)))
    baslik = baslik_link.get_text(strip=True)
    if not baslik:
        return None

    href = baslik_link["href"]
    full_url = href if href.startswith("http") else BASE_URL + href
    belge_id_match = re.search(r"/Goster/(\d+)", full_url)
    belge_id = int(belge_id_match.group(1)) if belge_id_match else None

    if not belge_id:
        return None

    # Belge numarası — en kısa metinli link genellikle odur
    belge_no_link = min(goster_links, key=lambda a: len(a.get_text(strip=True)))
    belge_no = belge_no_link.get_text(strip=True) if belge_no_link != baslik_link else None

    # Resmi Gazete tarihi ve sayısı — tüm satırdan regex ile
    row_text = row.get_text(" ", strip=True)
    rg_match = re.search(r"(\d{1,2}[./]\d{1,2}[./]\d{4})\s*[-–]\s*(\d+)", row_text)
    rg_tarih = rg_match.group(1) if rg_match else None
    rg_sayi = rg_match.group(2) if rg_match else None

    return {
        "baslik": baslik,
        "belge_no": belge_no,
        "resmi_gazete_tarih": rg_tarih,
        "resmi_gazete_sayi": rg_sayi,
        "belge_id": belge_id,
        "url": full_url,
    }


def scrape_kurumlar(session: requests.Session, kurumlar: dict[int, str], limit: int | None = None) -> list[dict]:
    """Her kurum için /Home/Kurum/{id} sayfasını çekip parse eder."""
    results: list[dict] = []
    kurum_items = list(kurumlar.items())
    if limit:
        kurum_items = kurum_items[:limit]

    total = len(kurum_items)
    print(f"\n{'='*60}")
    print(f"FAZ B — KURUM MEVZUAT ÇEKİMİ ({total} kurum)")
    print(f"{'='*60}")

    for i, (kurum_id, kurum_adi) in enumerate(kurum_items, 1):
        url = f"{BASE_URL}/Home/Kurum/{kurum_id}"
        print(f"\n[{i:4}/{total}] {kurum_adi[:55]} (ID: {kurum_id})")
        r = safe_get(session, url)
        if r is None:
            print("  [SKIP] Sayfa alınamadı.")
            continue

        kurum_data = parse_kurum_page(r.text, kurum_id, kurum_adi)
        toplam = sum(len(v) for v in kurum_data["mevzuat"].values())
        print(f"  → {toplam} mevzuat | Kategoriler: {list(kurum_data['mevzuat'].keys())}")

        if toplam > 0:
            results.append(kurum_data)

        # Her 25 kurumda bir ara kayıt
        if i % 25 == 0:
            save_json(MEVZUAT_FILE, results)

    save_json(MEVZUAT_FILE, results)
    return results


# ─── TEK KURUM MODU ───────────────────────────────────────────────────────────

def scrape_single_kurum(session: requests.Session, kurum_id: int):
    """Tek bir kurumu test amaçlı çeker ve sonucu gösterir."""
    # Kurum adını bulmaya çalış
    kurumlar = load_json(KURUMLAR_FILE, {})
    kurumlar = {int(k): v for k, v in kurumlar.items()}
    kurum_adi = kurumlar.get(kurum_id, f"Kurum-{kurum_id}")

    print(f"\n[TEST] Kurum: {kurum_adi} (ID: {kurum_id})")
    url = f"{BASE_URL}/Home/Kurum/{kurum_id}"
    r = safe_get(session, url)
    if r is None:
        print("[ERR] Sayfa alınamadı.")
        return

    kurum_data = parse_kurum_page(r.text, kurum_id, kurum_adi)
    toplam = sum(len(v) for v in kurum_data["mevzuat"].values())
    print(f"\n✅ {toplam} mevzuat bulundu.")
    for kategori, liste in kurum_data["mevzuat"].items():
        print(f"  {'─'*40}")
        print(f"  📂 {kategori} ({len(liste)} belge)")
        for m in liste[:3]:
            print(f"     • {m['baslik'][:70]}")
            if m["resmi_gazete_tarih"]:
                print(f"       RG: {m['resmi_gazete_tarih']} - {m['resmi_gazete_sayi']}")
            print(f"       {m['url']}")
        if len(liste) > 3:
            print(f"     ... ve {len(liste)-3} belge daha")

    # Tek kurum sonucunu da kaydet
    out = os.path.join(OUTPUT_DIR, f"kaysis_kurum_{kurum_id}.json")
    save_json(out, kurum_data)


# ─── ANA AKIŞ ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Specter.ai — KAYSİS/KMS Kurum Mevzuat Scraper"
    )
    parser.add_argument(
        "--mode",
        choices=["discover", "scrape", "all"],
        required=True,
        help="discover: kurumları bul | scrape: mevzuatları çek | all: ikisi birden",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Scrape'de işlenecek max kurum sayısı (test için)",
    )
    parser.add_argument(
        "--kurum-id",
        type=int,
        default=None,
        help="Tek kurum modu — bu ID'nin mevzuatını çek ve göster",
    )
    args = parser.parse_args()

    print("=" * 60)
    print("  Specter.ai — KAYSİS/KMS Kurum Mevzuat Scraper v1.0")
    print("=" * 60)

    session = build_session()

    # Tek kurum test modu
    if args.kurum_id:
        scrape_single_kurum(session, args.kurum_id)
        return

    kurumlar: dict[int, str] = {}

    if args.mode in ("discover", "all"):
        kurumlar = discover_kurum_ids(session)

    if args.mode in ("scrape", "all"):
        if not kurumlar:
            kurumlar = load_json(KURUMLAR_FILE, {})
            kurumlar = {int(k): v for k, v in kurumlar.items()}
        if not kurumlar:
            print("[ERR] Kurum listesi bulunamadı. Önce --mode discover çalıştırın.")
            return
        results = scrape_kurumlar(session, kurumlar, limit=args.limit)
        total_mevzuat = sum(
            sum(len(v) for v in k["mevzuat"].values()) for k in results
        )
        print(f"\n{'='*60}")
        print(f"✅ TAMAMLANDI")
        print(f"   Kurum: {len(results)}")
        print(f"   Toplam Mevzuat: {total_mevzuat}")
        print(f"   Çıktı: {MEVZUAT_FILE}")
        print(f"{'='*60}")


if __name__ == "__main__":
    main()
