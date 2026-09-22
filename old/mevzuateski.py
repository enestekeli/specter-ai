#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import hashlib
import asyncio
import aiohttp
import aiofiles
import re
from pathlib import Path
from bs4 import BeautifulSoup

BASE_URL   = "https://mevzuat.gov.tr"
LIST_URL   = f"{BASE_URL}/anasayfa/MevzuatDatatable"

RAW_DIR    = Path("data/raw/mevzuat")
STATE_DIR  = Path("data/state/mevzuat")
PROGRESS_FILE = STATE_DIR / "progress.json"

PAGE_SIZE   = 100
FILE_CONC   = 10
TIMEOUT     = aiohttp.ClientTimeout(total=60)

os.makedirs(RAW_DIR, exist_ok=True)
os.makedirs(STATE_DIR, exist_ok=True)

# ---------- HASH ----------
def sha256_bytes(data: bytes):
    return hashlib.sha256(data).hexdigest()

# ---------- STATE ----------
if PROGRESS_FILE.exists():
    with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
        state = json.load(f)
else:
    state = {"done": {}, "stats": {"pdf": 0, "html": 0, "updated": 0, "unchanged": 0, "error": 0}}

done = state["done"]
stats = state["stats"]

def save_state():
    state["stats"] = stats
    with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)

# ---------- FETCH (retry + connection fix) ----------
async def fetch_with_retry(session, url, retries=3, expect_pdf=False):
    for attempt in range(1, retries+1):
        try:
            async with session.get(url, timeout=TIMEOUT) as r:
                if r.status == 200:
                    try:
                        data = await r.read()
                    except Exception:
                        continue
                    if expect_pdf and "application/pdf" not in r.headers.get("Content-Type", ""):
                        return None, None
                    return r, data
        except Exception:
            await asyncio.sleep(2)
    return None, None

# ---------- LIST (ASLA SAYFA ATLAMAZ) ----------
async def fetch_list(session, start):
    payload = {
        "draw": 1,
        "columns": [{ "data": None, "name": "", "searchable": True, "orderable": False,
                      "search": {"value": "", "regex": False}}]*3,
        "order": [],
        "start": start,
        "length": PAGE_SIZE,
        "search": {"value": "", "regex": False},
        "parameters": { "AranacakIfade": "", "AranacakYer": "Baslik",
                        "TamCumle": False, "MevzuatTur": 0, "GenelArama": True }
    }

    while True:
        try:
            async with session.post(LIST_URL, json=payload, timeout=TIMEOUT) as resp:
                if resp.status == 200:
                    return await resp.json()
        except Exception:
            pass
        await asyncio.sleep(3)

# ---------- DOWNLOAD ----------
async def download_file(session, row, sem):
    no     = row.get("mevzuatNo")
    baslik = row.get("mevAdi")
    tur    = row.get("mevzuatTur")
    tertip = row.get("mevzuatTertip")
    html_link = BASE_URL + "/" + row.get("url")
    key = f"{tur}-{tertip}-{no}"

    async with sem:
        content, ext = None, None

        # 1️⃣ Direkt PDF
        pdf_url = f"{BASE_URL}/MevzuatMetin/{tur}.{tertip}.{no}.pdf"
        r, data = await fetch_with_retry(session, pdf_url, expect_pdf=True)
        if r and data:
            content, ext = data, "pdf"

        # 2️⃣ GeneratePdf
        if not content:
            r_html, html_data = await fetch_with_retry(session, html_link)
            if r_html and html_data:
                soup = BeautifulSoup(html_data, "html.parser")
                a = soup.find("a", href=re.compile("GeneratePdf"))
                if a:
                    url = BASE_URL + a["href"]
                    r2, data = await fetch_with_retry(session, url, expect_pdf=True)
                    if r2 and data:
                        content, ext = data, "pdf"

        # 3️⃣ HTML içi PDF + DOC
        if not content and r_html and html_data:
            soup = BeautifulSoup(html_data, "html.parser")

            tag = soup.find("a", href=re.compile(r"\.pdf$")) or \
                  soup.find("iframe", src=re.compile(r"\.pdf$"))

            if tag:
                url = tag.get("href") or tag.get("src")
                if not url.startswith("http"):
                    url = BASE_URL + url
                r3, data = await fetch_with_retry(session, url, expect_pdf=True)
                if r3 and data:
                    content, ext = data, "pdf"

            if not content:
                doc = soup.find("a", href=re.compile(r"\.doc"))
                if doc:
                    url = doc["href"]
                    if not url.startswith("http"):
                        url = BASE_URL + url
                    r4, data = await fetch_with_retry(session, url)
                    if r4 and data:
                        content, ext = data, "doc"

        # 4️⃣ HTML fallback + ÇALIŞMA KONTROL
        if not content and r_html and html_data:
            txt = html_data.decode("utf-8", errors="ignore").lower()
            if "çalışma" in txt or "bakım" in txt or "hata" in txt:
                stats["error"] += 1
                return
            content, ext = html_data, "html"

        if not content:
            return

        path = RAW_DIR / f"{key}.{ext}"
        new_hash = sha256_bytes(content)

        if key in done:
            old = done[key]
            if old["hash"] == new_hash and old["ext"] == ext:
                stats["unchanged"] += 1
                return
            else:
                old_file = RAW_DIR / f"{key}.{old['ext']}"
                if old_file.exists():
                    os.remove(old_file)
                stats["updated"] += 1

        async with aiofiles.open(path, "wb") as f:
            await f.write(content)

        done[key] = {"hash": new_hash, "ext": ext}
        stats["pdf"] += 1 if ext in ["pdf","doc"] else 0
        stats["html"] += 1 if ext == "html" else 0
        save_state()

# ---------- MAIN ----------
async def main():
    async with aiohttp.ClientSession(
        timeout=TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0",
                 "Content-Type": "application/json",
                 "X-Requested-With": "XMLHttpRequest"}
    ) as session:

        await session.get(BASE_URL + "/aramasonuc")

        first = await fetch_list(session, 0)
        total = first.get("recordsTotal", 0)
        print(f"📊 Toplam: {total}")

        sem = asyncio.Semaphore(FILE_CONC)

        for start in range(0, total, PAGE_SIZE):
            page = await fetch_list(session, start)
            tasks = [download_file(session, r, sem) for r in page.get("data", [])]
            await asyncio.gather(*tasks)

            print("\n--- Sayfa ---")
            print(stats)

        print("\n🔥 FINAL")
        print(stats)

if __name__ == "__main__":
    asyncio.run(main())