"""
Specter.ai — KAYSİS Mevzuat Filtresi
=====================================
Bu script, kaysis_kurumlar.json içindeki tüm kurumları tarar.
Her kurumun KMS (kms.kaysis.gov.tr) sayfasına bakarak mevzuat
sayısını kontrol eder ve sonuçları iki dosyaya ayırır:

  kurumlar_mevzuatli.json   → Mevzuat sayfası dolu kurumlar (RAG hedefi)
  kurumlar_mevzuatsiz.json  → Mevzuat sayfası boş kurumlar (elenecekler)
  kurumlar_master_index.md  → Sadece mevzuatlı kurumların nihai tablosu

Kullanım:
  python kaysis_mevzuat_filter.py               # Tüm kurumlar
  python kaysis_mevzuat_filter.py --limit 50    # İlk 50 ile test
  python kaysis_mevzuat_filter.py --resume      # Kaldığı yerden devam et
"""

import argparse
import re

from bs4 import BeautifulSoup
from kaysis_common import (
    build_session as shared_build_session,
    load_json,
    safe_get as shared_safe_get,
    save_json,
)

# ─── KONFİGÜRASYON ────────────────────────────────────────────────────────────
BASE_URL        = "https://kms.kaysis.gov.tr"
KURUMLAR_FILE   = "kaysis_kurumlar.json"
EDEVLET_FILE    = "edevlet_kurumlar.json"
OUT_MEVZUATLI   = "kurumlar_mevzuatli.json"
OUT_MEVZUATSIZ  = "kurumlar_mevzuatsiz.json"
OUT_MD          = "kurumlar_master_index.md"
PROGRESS_FILE   = "filter_progress.json"

REQUEST_DELAY_MIN = 0.5
REQUEST_DELAY_MAX = 1.2

SESSION_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9",
    "Referer": BASE_URL + "/",
}

# ─── YARDIMCI ─────────────────────────────────────────────────────────────────

def build_session():
    return shared_build_session(base_url=BASE_URL, headers=SESSION_HEADERS)


def safe_get(session, url, retries=3):
    return shared_safe_get(
        session,
        url,
        retries=retries,
        delay_min=REQUEST_DELAY_MIN,
        delay_max=REQUEST_DELAY_MAX,
        timeout=20,
        rate_limit_wait_base=15,
        retry_wait_base=3,
        on_rate_limit=lambda message: print(f"  [RATE LIMIT] {message}"),
        on_request_error=lambda message: print(f"  [ERR] {message}"),
    )


def count_mevzuat(html: str) -> int:
    """
    Kurum sayfasındaki tüm H3 sayı etiketlerini toplayarak
    toplam mevzuat belge sayısını döndürür.
    Örnek: "Kurum Yönetmelikleri106" → 106
    """
    return inspect_mevzuat_page(html)["count"]


def inspect_mevzuat_page(html: str) -> dict:
    """H3 toplamı ve trMain satırlarını birlikte değerlendirir."""
    soup = BeautifulSoup(html, "html.parser")
    h3_total = 0
    for h3 in soup.find_all("h3"):
        text = h3.get_text(strip=True)
        match = re.search(r"(\d+)$", text)
        if match:
            h3_total += int(match.group(1))

    row_total = len(soup.find_all("tr", class_=lambda c: c and "trMain" in c))
    final_count = max(h3_total, row_total)

    if h3_total > 0 and row_total > 0:
        signal = "h3+rows"
    elif h3_total > 0:
        signal = "h3_only"
    elif row_total > 0:
        signal = "rows_only"
    else:
        signal = "empty"

    return {
        "count": final_count,
        "h3_count": h3_total,
        "row_count": row_total,
        "signal": signal,
        "mismatch": h3_total > 0 and row_total > 0 and h3_total != row_total,
    }


def build_edevlet_map():
    """e-Devlet verisinden kurum adı → {official_site, edevlet_link} eşlemesi oluşturur."""
    edevlet = load_json(EDEVLET_FILE, {})
    mapping = {}
    for cat, items in edevlet.get("categories", {}).items():
        for item in items:
            key = item["name"].upper().strip()
            mapping[key] = item
    return mapping


def generate_markdown(mevzuatli: list):
    """Mevzuatlı kurumlar için tablo MD üretir."""
    md = "# 🏰 Specter.ai - Mevzuatlı Kurumlar Master İndeksi\n\n"
    md += f"Bu döküman, KAYSİS üzerinde **aktif mevzuatı bulunan** {len(mevzuatli)} kurumu listeler.\n\n"
    md += "| No | Kurum Adı | Mevzuat Sayısı | Resmi Web Sitesi | KAYSİS ID |\n"
    md += "| :--- | :--- | :---: | :--- | :--- |\n"
    for idx, item in enumerate(sorted(mevzuatli, key=lambda x: x["name"]), 1):
        name = item["name"]
        count = item.get("mevzuat_count", 0)
        official = item.get("official_site", "-")
        k_id = item.get("kaysis_id", "-")
        off_cell = f"[{official}]({official})" if official.startswith("http") else official
        md += f"| {idx} | **{name}** | {count} | {off_cell} | `{k_id}` |\n"
    md += f"\n---\n**Son Güncelleme:** 2026-03-26 | **Toplam:** {len(mevzuatli)} Kurum\n"
    with open(OUT_MD, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"  [MD] {OUT_MD} güncellendi ({len(mevzuatli)} kurum)")


# ─── ANA AKIŞ ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Specter.ai — KAYSİS Mevzuat Filtresi")
    parser.add_argument("--limit", type=int, default=None, help="Test için max kurum sayısı")
    parser.add_argument("--resume", action="store_true", help="Kaldığı yerden devam et")
    args = parser.parse_args()

    # 1. Kurumları yükle
    kurumlar_raw = load_json(KURUMLAR_FILE, {})
    kurumlar = {int(k): v for k, v in kurumlar_raw.items()}

    # 2. e-Devlet eşlemesi (resmi site bilgileri için)
    edevlet_map = build_edevlet_map()

    # 3. İlerlemeyi yükle (resume moduysa)
    progress = load_json(PROGRESS_FILE, {"mevzuatli": [], "mevzuatsiz": [], "done_ids": []})
    done_ids = set(progress.get("done_ids", []))
    mevzuatli = progress.get("mevzuatli", [])
    mevzuatsiz = progress.get("mevzuatsiz", [])

    # 4. Filtrelenecek kurumları hazırla
    items = [(kid, kname) for kid, kname in kurumlar.items() if kid not in done_ids]
    if args.limit:
        items = items[:args.limit]

    total = len(items) + len(done_ids)
    print("=" * 60)
    print(f"  Specter.ai — KAYSİS Mevzuat Filtresi")
    print(f"  Toplam: {total} | Taranacak: {len(items)} | Atlanacak (done): {len(done_ids)}")
    print("=" * 60)

    session = build_session()

    completed = len(done_ids)
    for i, (k_id, k_name) in enumerate(items, 1):
        completed += 1
        url = f"{BASE_URL}/Home/Kurum/{k_id}"
        print(f"[{completed:4}/{total}] {k_name[:55]}", end=" ... ")

        r = safe_get(session, url)
        if r is None:
            print("[SKIP]")
            continue

        inspection = inspect_mevzuat_page(r.text)
        count = inspection["count"]
        print(f"{count} mevzuat")

        # e-Devlet ile zenginleştir
        clean_name = k_name.upper().strip()
        edev = edevlet_map.get(clean_name, {})
        entry = {
            "name": k_name,
            "kaysis_id": str(k_id),
            "mevzuat_count": count,
            "mevzuat_h3_count": inspection["h3_count"],
            "mevzuat_row_count": inspection["row_count"],
            "mevzuat_signal": inspection["signal"],
            "mevzuat_count_mismatch": inspection["mismatch"],
            "official_site": edev.get("official_site", "-"),
            "edevlet_link": edev.get("edevlet_link", "-"),
            "kaysis_url": url,
        }

        if count > 0:
            mevzuatli.append(entry)
        else:
            mevzuatsiz.append(entry)

        done_ids.add(k_id)

        # Her 50 kurumda bir ara kayıt
        if i % 50 == 0:
            save_json(PROGRESS_FILE, {"mevzuatli": mevzuatli, "mevzuatsiz": mevzuatsiz, "done_ids": list(done_ids)})
            save_json(OUT_MEVZUATLI, mevzuatli)
            save_json(OUT_MEVZUATSIZ, mevzuatsiz)
            generate_markdown(mevzuatli)
            print(f"\n  [ARA KAYIT] Mevzuatlı: {len(mevzuatli)} | Mevzuatsız: {len(mevzuatsiz)}\n")

    # Final kayıt
    save_json(PROGRESS_FILE, {"mevzuatli": mevzuatli, "mevzuatsiz": mevzuatsiz, "done_ids": list(done_ids)})
    save_json(OUT_MEVZUATLI, mevzuatli)
    save_json(OUT_MEVZUATSIZ, mevzuatsiz)
    generate_markdown(mevzuatli)

    print("\n" + "=" * 60)
    print(f"  ✅ TAMAMLANDI")
    print(f"  Mevzuatlı Kurum : {len(mevzuatli)}")
    print(f"  Mevzuatsız Kurum: {len(mevzuatsiz)}")
    print(f"  Çıktılar:")
    print(f"    {OUT_MEVZUATLI}")
    print(f"    {OUT_MEVZUATSIZ}")
    print(f"    {OUT_MD}")
    print("=" * 60)


if __name__ == "__main__":
    main()
