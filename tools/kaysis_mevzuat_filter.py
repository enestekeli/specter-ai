"""
Specter.ai - KAYSIS Mevzuat Filtresi
====================================
Bu script, KAYSIS kurum listesini tarar ve mevzuatli / mevzuatsiz kurumlari ayirir.

Kullanim:
  python tools/kaysis_mevzuat_filter.py
  python tools/kaysis_mevzuat_filter.py --limit 50
  python tools/kaysis_mevzuat_filter.py --resume
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


BASE_URL = "https://kms.kaysis.gov.tr"
CONFIG_DIR = ROOT_DIR / "config"
KURUMLAR_FILE = CONFIG_DIR / "kaysis_kurumlar.json"
EDEVLET_FILE = CONFIG_DIR / "edevlet_kurumlar.json"
OUT_MEVZUATLI = CONFIG_DIR / "kurumlar_mevzuatli.json"
OUT_MEVZUATSIZ = CONFIG_DIR / "kurumlar_mevzuatsiz.json"
OUT_MD = CONFIG_DIR / "kurumlar_master_index.md"
PROGRESS_FILE = CONFIG_DIR / "filter_progress.json"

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


def load_json(path: str | Path, default: Any) -> Any:
    file_path = Path(path)
    if file_path.exists():
        return json.loads(file_path.read_text(encoding="utf-8"))
    return default


def save_json(path: str | Path, data: Any, *, indent: int = 2) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(data, ensure_ascii=False, indent=indent), encoding="utf-8")


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(SESSION_HEADERS)
    try:
        session.get(BASE_URL + "/", timeout=15)
    except Exception:
        pass
    return session


def safe_get(session: requests.Session, url: str, retries: int = 3) -> requests.Response | None:
    for attempt in range(1, retries + 1):
        try:
            time.sleep(random.uniform(REQUEST_DELAY_MIN, REQUEST_DELAY_MAX))
            response = session.get(url, timeout=20)
            if response.status_code == 200:
                return response
            if response.status_code == 429:
                wait = 15 * attempt
                print(f"  [RATE LIMIT] {wait}s bekleniyor ({url})")
                time.sleep(wait)
                continue
            if response.status_code == 404:
                return None
            print(f"  [ERR] HTTP {response.status_code}: {url} (deneme {attempt}/{retries})")
        except requests.RequestException as exc:
            print(f"  [ERR] {exc} (deneme {attempt}/{retries})")
        time.sleep(3 * attempt)
    return None


def count_mevzuat(html: str) -> int:
    return inspect_mevzuat_page(html)["count"]


def inspect_mevzuat_page(html: str) -> dict[str, Any]:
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


def build_edevlet_map() -> dict[str, dict[str, Any]]:
    edevlet = load_json(EDEVLET_FILE, {})
    mapping: dict[str, dict[str, Any]] = {}
    for items in edevlet.get("categories", {}).values():
        for item in items:
            key = item["name"].upper().strip()
            mapping[key] = item
    return mapping


def generate_markdown(mevzuatli: list[dict[str, Any]]) -> None:
    md = "# Specter.ai - Mevzuatli Kurumlar Master Indeksi\n\n"
    md += f"Bu dokuman, KAYSIS uzerinde aktif mevzuati bulunan {len(mevzuatli)} kurumu listeler.\n\n"
    md += "| No | Kurum Adi | Mevzuat Sayisi | Resmi Web Sitesi | KAYSIS ID |\n"
    md += "| :--- | :--- | :---: | :--- | :--- |\n"
    for idx, item in enumerate(sorted(mevzuatli, key=lambda x: x["name"]), 1):
        official = item.get("official_site", "-")
        off_cell = f"[{official}]({official})" if official.startswith("http") else official
        md += (
            f"| {idx} | **{item['name']}** | {item.get('mevzuat_count', 0)} | "
            f"{off_cell} | `{item.get('kaysis_id', '-')}` |\n"
        )
    md += f"\n---\n**Toplam:** {len(mevzuatli)} Kurum\n"
    OUT_MD.write_text(md, encoding="utf-8")
    print(f"  [MD] {OUT_MD} guncellendi ({len(mevzuatli)} kurum)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Specter.ai - KAYSIS Mevzuat Filtresi")
    parser.add_argument("--limit", type=int, default=None, help="Test icin max kurum sayisi")
    parser.add_argument("--resume", action="store_true", help="Kaldigi yerden devam et")
    args = parser.parse_args()

    kurumlar_raw = load_json(KURUMLAR_FILE, {})
    kurumlar = {int(k): v for k, v in kurumlar_raw.items()}
    edevlet_map = build_edevlet_map()

    progress = load_json(PROGRESS_FILE, {"mevzuatli": [], "mevzuatsiz": [], "done_ids": []})
    done_ids = set(progress.get("done_ids", [])) if args.resume else set()
    mevzuatli = progress.get("mevzuatli", []) if args.resume else []
    mevzuatsiz = progress.get("mevzuatsiz", []) if args.resume else []

    items = [(kid, kname) for kid, kname in kurumlar.items() if kid not in done_ids]
    if args.limit:
        items = items[: args.limit]

    total = len(items) + len(done_ids)
    print("=" * 60)
    print("  Specter.ai - KAYSIS Mevzuat Filtresi")
    print(f"  Toplam: {total} | Taranacak: {len(items)} | Atlanacak (done): {len(done_ids)}")
    print("=" * 60)

    session = build_session()
    completed = len(done_ids)

    for i, (k_id, k_name) in enumerate(items, 1):
        completed += 1
        url = f"{BASE_URL}/Home/Kurum/{k_id}"
        print(f"[{completed:4}/{total}] {k_name[:55]}", end=" ... ")

        response = safe_get(session, url)
        if response is None:
            print("[SKIP]")
            continue

        inspection = inspect_mevzuat_page(response.text)
        count = inspection["count"]
        print(f"{count} mevzuat")

        edev = edevlet_map.get(k_name.upper().strip(), {})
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

        if i % 50 == 0:
            save_json(PROGRESS_FILE, {"mevzuatli": mevzuatli, "mevzuatsiz": mevzuatsiz, "done_ids": sorted(done_ids)})
            save_json(OUT_MEVZUATLI, mevzuatli)
            save_json(OUT_MEVZUATSIZ, mevzuatsiz)
            generate_markdown(mevzuatli)
            print(f"\n  [ARA KAYIT] Mevzuatli: {len(mevzuatli)} | Mevzuatsiz: {len(mevzuatsiz)}\n")

    save_json(PROGRESS_FILE, {"mevzuatli": mevzuatli, "mevzuatsiz": mevzuatsiz, "done_ids": sorted(done_ids)})
    save_json(OUT_MEVZUATLI, mevzuatli)
    save_json(OUT_MEVZUATSIZ, mevzuatsiz)
    generate_markdown(mevzuatli)

    print("\n" + "=" * 60)
    print("  TAMAMLANDI")
    print(f"  Mevzuatli Kurum : {len(mevzuatli)}")
    print(f"  Mevzuatsiz Kurum: {len(mevzuatsiz)}")
    print("  Ciktilar:")
    print(f"    {OUT_MEVZUATLI}")
    print(f"    {OUT_MEVZUATSIZ}")
    print(f"    {OUT_MD}")
    print("=" * 60)


if __name__ == "__main__":
    main()
