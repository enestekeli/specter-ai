#!/usr/bin/env python3
"""Danistay karar arsiv indirici (kurum klasorleme + JSON + resume)."""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from html import unescape as html_unescape
from pathlib import Path
from threading import Lock
from typing import Any
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import Checkpoint, TerminalReporter, atomic_write_json, setup_logger
from specter.core import HashRegistry, atomic_append_jsonl, ensure_jsonl_artifact, write_run_summary

BASE_URL = "https://karararama.danistay.gov.tr"
SEARCH_URL = BASE_URL + "/?dokumanTuruAdi=DANISTAYKARAR"
DETAIL_SEARCH_URL = BASE_URL + "/detayliArama"
DETAIL_LIST_URL = BASE_URL + "/aramadetaylist"
DOCUMENT_URL = BASE_URL + "/getDokuman"

OUT_DIR = Path("data/raw/kararlar/danistay")
STATE_DIR = Path("data/registry")
LOG_FILE = Path("logs/scrapers/danistay.log")
PROXY_FILE = Path(__file__).resolve().parent / "proxy.txt"
ERRORS_FILE = OUT_DIR / "errors.jsonl"
PROGRESS_FILE = STATE_DIR / "danistay_progress.json"

DEFAULT_WORKERS = 8
DEFAULT_LIST_INTERVAL = 0.35
DEFAULT_DOC_INTERVAL = 0.15
DEFAULT_TIMEOUT = 35
PAGE_SIZE = 100

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("danistay", throttle_seconds=0.2)
_proxy_lock = Lock()
_proxy_pool: list[str] = []


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def slugify(value: str) -> str:
    value = normalize_space(value)
    value = value.replace("İ", "i").replace("ı", "i").replace("Ç", "c").replace("ç", "c")
    value = value.replace("Ğ", "g").replace("ğ", "g").replace("Ö", "o").replace("ö", "o")
    value = value.replace("Ş", "s").replace("ş", "s").replace("Ü", "u").replace("ü", "u")
    value = value.lower()
    value = re.sub(r"[^a-z0-9]+", "_", value).strip("_")
    return value[:120] or "kurum_bilinmiyor"


def to_iso_date(value: str) -> str:
    m = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", normalize_space(value))
    if not m:
        return ""
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"


def parse_int_loose(value: Any, default: int = 0) -> int:
    raw = normalize_space(str(value or ""))
    digits = re.sub(r"[^\d]", "", raw)
    if not digits:
        return default
    try:
        return int(digits)
    except Exception:
        return default


def load_progress() -> dict[str, Any]:
    if PROGRESS_FILE.exists():
        return json.loads(PROGRESS_FILE.read_text(encoding="utf-8"))
    return {}


def save_progress(progress: dict[str, Any]) -> None:
    atomic_write_json(PROGRESS_FILE, progress)


def chamber_start_page(progress: dict[str, Any], chamber: str) -> int:
    entry = progress.get(chamber, {})
    return entry.get("last_page", 0) + 1


def mark_chamber_page_done(progress: dict[str, Any], chamber: str, page: int, total_pages: int) -> None:
    entry = progress.setdefault(chamber, {})
    entry["last_page"] = page
    entry["total_pages"] = total_pages
    save_progress(progress)


def load_proxies() -> int:
    global _proxy_pool
    if not PROXY_FILE.exists():
        return 0
    lines = [ln.strip() for ln in PROXY_FILE.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    out: list[str] = []
    for line in lines:
        if line.startswith(("http://", "https://", "socks5://")):
            out.append(line)
        else:
            out.append(f"http://{line}")
    _proxy_pool = out
    return len(_proxy_pool)


def choose_proxy() -> str | None:
    if not _proxy_pool:
        return None
    with _proxy_lock:
        return random.choice(_proxy_pool)


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    context: str,
    json_payload: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = 6,
) -> requests.Response:
    headers = {"Referer": SEARCH_URL if method == "GET" else BASE_URL}
    for attempt in range(1, retries + 1):
        proxy = choose_proxy()
        proxies = {"http": proxy, "https": proxy} if proxy else None
        try:
            if method == "GET":
                resp = session.get(url, headers=headers, timeout=timeout, proxies=proxies)
            else:
                resp = session.post(url, headers={**headers, "Content-Type": "application/json"}, json=json_payload, timeout=timeout, proxies=proxies)
            if resp.status_code == 200:
                return resp
            if resp.status_code in (403, 418, 429):
                delay = min(20.0, attempt * 1.2 + random.uniform(0.0, 1.0))
                log.warning("gecici engel | context=%s | status=%s | deneme=%s | bekleme=%.2fs", context, resp.status_code, attempt, delay)
                time.sleep(delay)
                continue
            raise RuntimeError(f"HTTP {resp.status_code}")
        except Exception as exc:
            if attempt == retries:
                raise RuntimeError(f"Istek basarisiz | {context} | {exc}") from exc
            time.sleep(min(8.0, attempt * 0.8 + random.uniform(0.0, 0.8)))
    raise RuntimeError(f"Istek basarisiz | {context}")


def parse_search_page(session: requests.Session) -> list[str]:
    resp = request_with_retry(session, "GET", SEARCH_URL, context="arama sayfasi")
    soup = BeautifulSoup(resp.text, "html.parser")
    chambers = [normalize_space(opt.get("value", "")) for opt in soup.select("#daire option") if normalize_space(opt.get("value", ""))]
    if not chambers:
        raise RuntimeError("Daire listesi okunamadi")
    return chambers


def parse_list_response(raw_text: str) -> dict[str, Any]:
    raw = (raw_text or "").strip()
    if not raw:
        raise RuntimeError("Bos liste yaniti")

    if raw.startswith("{"):
        return json.loads(raw)

    if raw.lower().startswith("<html") or raw.lower().startswith("<!doctype"):
        soup = BeautifulSoup(raw, "html.parser")
        p = soup.select_one("body p")
        if p and p.get_text(strip=True).startswith("{"):
            return json.loads(p.get_text(strip=True))

    if raw.startswith("<"):
        soup = BeautifulSoup(raw, "xml")
        root = soup.find("adaletresponsedto")
        if root:
            data_node = root.find("data")
            rows: list[dict[str, Any]] = []
            if data_node:
                # XML semasi: <data><data>...item...</data><draw>...</draw>...</data>
                items_parent = data_node.find("data") or data_node
                for item in items_parent.find_all("data", recursive=False):
                    rows.append(
                        {
                            "id": normalize_space(item.find_text("id", "")),
                            "daireKurul": normalize_space(item.find_text("dairekurul", "")),
                            "esasNo": normalize_space(item.find_text("esasno", "")),
                            "kararNo": normalize_space(item.find_text("kararno", "")),
                            "kararTarihi": normalize_space(item.find_text("karartarihi", "")),
                            "arananKelime": normalize_space(item.find_text("aranankelime", "")),
                        }
                    )
            total_node = root.find("recordsTotal") or root.find("recordstotal")
            fmty_node = root.find("FMTY") or root.find("fmty")
            fmte_node = root.find("FMTE") or root.find("fmte")
            total = parse_int_loose(total_node.get_text(strip=True) if total_node else "", default=len(rows))
            return {
                "data": {"data": rows, "recordsTotal": total},
                "metadata": {"FMTY": normalize_space(fmty_node.get_text(strip=True) if fmty_node else "SUCCESS"), "FMTE": normalize_space(fmte_node.get_text(strip=True) if fmte_node else "")},
            }
    raise RuntimeError("Liste yaniti parse edilemedi")


def extract_rows(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    metadata = payload.get("metadata") or {}
    if normalize_space(str(metadata.get("FMTY", ""))).upper() == "ERROR":
        raise RuntimeError(f"API hata: {metadata.get('FMTE') or 'unknown'}")
    data = payload.get("data")
    if data is None:
        raise RuntimeError(f"API hata: data null, metadata={metadata}")
    rows = data.get("data") or []
    total = parse_int_loose(data.get("recordsTotal"), default=len(rows))
    return rows, total


def parse_document(html: str) -> dict[str, Any]:
    soup = BeautifulSoup(html, "html.parser")
    hidden = soup.select_one("#hiddencontent")
    decoded_html = html_unescape(hidden.decode_contents()) if hidden else ""
    target_soup = BeautifulSoup(decoded_html, "html.parser") if decoded_html else soup
    lines = [normalize_space(line) for line in target_soup.get_text("\n", strip=False).splitlines() if normalize_space(line)]
    text = "\n".join(lines)
    return {
        "title_line": lines[0] if lines else "",
        "document_text": text,
        "text_length": len(text),
        "line_count": len(lines),
        "parsed_esas_no": normalize_space(re.search(r"Esas No\s*:\s*([^\n]+)", text, re.I).group(1)) if re.search(r"Esas No\s*:\s*([^\n]+)", text, re.I) else "",
        "parsed_karar_no": normalize_space(re.search(r"Karar No\s*:\s*([^\n]+)", text, re.I).group(1)) if re.search(r"Karar No\s*:\s*([^\n]+)", text, re.I) else "",
    }


def scrape_chamber_rows(
    session: requests.Session,
    *,
    chamber: str,
    start_page: int,
    progress: dict[str, Any],
    limit_rows: int = 0,
    list_interval: float = DEFAULT_LIST_INTERVAL,
) -> list[dict[str, Any]]:
    request_with_retry(
        session,
        "POST",
        DETAIL_SEARCH_URL,
        context=f"detayliArama|{chamber}",
        json_payload={"data": {"daire": chamber}},
    )
    page = max(1, start_page)
    discovered: list[dict[str, Any]] = []
    total_pages = 1
    while True:
        payload = {"data": {"daire": chamber, "pageSize": str(PAGE_SIZE), "pageNumber": str(page)}}
        resp = request_with_retry(session, "POST", DETAIL_LIST_URL, context=f"liste|{chamber}|{page}", json_payload=payload)
        rows, total = extract_rows(parse_list_response(resp.text))
        if page == start_page:
            total_pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        if not rows:
            break
        for row in rows:
            decision_id = normalize_space(str(row.get("id") or ""))
            if not decision_id:
                continue
            chamber_label = normalize_space(str(row.get("daireKurul") or chamber))
            aranan_kelime = normalize_space(str(row.get("arananKelime") or chamber_label or chamber))
            discovered.append(
                {
                    "doc_id": f"danistay_{decision_id}",
                    "decision_id": decision_id,
                    "daire_kurul": chamber_label,
                    "kurum_slug": slugify(chamber_label),
                    "esas_no": normalize_space(str(row.get("esasNo") or "")),
                    "karar_no": normalize_space(str(row.get("kararNo") or "")),
                    "karar_tarihi": normalize_space(str(row.get("kararTarihi") or "")),
                    "karar_tarihi_iso": to_iso_date(str(row.get("kararTarihi") or "")),
                    "aranan_kelime": aranan_kelime,
                    "detail_url": f"{DOCUMENT_URL}?id={quote(decision_id)}&arananKelime={quote(aranan_kelime)}",
                }
            )
        mark_chamber_page_done(progress, chamber, page, total_pages)
        terminal.progress("listeleme", current=min(page, total_pages), total=total_pages, daire=chamber_label, bulunan=len(discovered))
        if limit_rows and len(discovered) >= limit_rows:
            return discovered[:limit_rows]
        if page >= total_pages:
            break
        page += 1
        time.sleep(list_interval + random.uniform(0.0, 0.15))
    return discovered


def download_one(
    session: requests.Session,
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    doc_interval: float,
    dry_run: bool,
) -> tuple[str, str]:
    doc_id = item["doc_id"]
    if checkpoint.is_done(doc_id):
        return "skip", doc_id
    kurum_dir = OUT_DIR / item["kurum_slug"]
    kurum_dir.mkdir(parents=True, exist_ok=True)
    out_path = kurum_dir / f"{doc_id}.json"
    if dry_run:
        meta_path = OUT_DIR / "metadata" / f"meta_{doc_id}.json"
        atomic_write_json(meta_path, {"doc_id": doc_id, "saved_path": str(out_path), "dry_run": True, "fetched_at": datetime.now().isoformat()})
        checkpoint.mark(doc_id, had_artifact=False)
        return "dry_run", doc_id

    time.sleep(doc_interval)
    resp = request_with_retry(session, "GET", item["detail_url"], context=f"belge|{doc_id}")
    parsed = parse_document(resp.text)
    if parsed["text_length"] < 80:
        raise RuntimeError(f"belge metni cok kisa: {parsed['text_length']}")
    artifact = {
        "source": "danistay",
        "doc_type": "karar",
        "doc_id": doc_id,
        "decision_id": item["decision_id"],
        "kurum": item["daire_kurul"],
        "kurum_slug": item["kurum_slug"],
        "esas_no": item["esas_no"],
        "karar_no": item["karar_no"],
        "karar_tarihi": item["karar_tarihi"],
        "karar_tarihi_iso": item["karar_tarihi_iso"],
        "aranan_kelime": item["aranan_kelime"],
        "detail_url": item["detail_url"],
        "title": f"{item['daire_kurul']} {item['esas_no']} E. {item['karar_no']} K.".strip(),
        "title_line": parsed["title_line"],
        "document_text": parsed["document_text"],
        "text_length": parsed["text_length"],
        "line_count": parsed["line_count"],
        "parsed_esas_no": parsed["parsed_esas_no"],
        "parsed_karar_no": parsed["parsed_karar_no"],
        "fetched_at": datetime.now().isoformat(),
    }
    temp_path = out_path.with_suffix(f".json.download.{random.randint(1000, 9999)}")
    temp_path.write_bytes(json.dumps(artifact, ensure_ascii=False, indent=2).encode("utf-8"))
    reg = hash_registry.check_and_register(temp_path, doc_id, "danistay", path_hint=str(out_path))
    if reg["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        checkpoint.mark(doc_id, had_artifact=False)
        return "duplicate", doc_id
    temp_path.replace(out_path)
    checkpoint.mark(doc_id, had_artifact=True)
    return "downloaded", doc_id


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Danistay karar arsiv scraper (kurum klasorleme)")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--limit", type=int, default=0, help="Toplam item limiti (0 = sinirsiz)")
    parser.add_argument("--limit-per-chamber", type=int, default=0, help="Daire basina limit")
    parser.add_argument("--chamber", default="", help="Tek daire/kurul")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--resume-listing", action="store_true", help="Daire listeleme sayfasini progress dosyasindan devam ettir")
    parser.add_argument("--list-interval", type=float, default=DEFAULT_LIST_INTERVAL)
    parser.add_argument("--doc-interval", type=float, default=DEFAULT_DOC_INTERVAL)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-proxy", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "metadata").mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    checkpoint_file = STATE_DIR / ".checkpoint_danistay.json"
    hash_registry_file = STATE_DIR / ".hash_registry_danistay.json"
    checkpoint = Checkpoint(checkpoint_file, save_every=100)
    hash_registry = HashRegistry(hash_registry_file, save_every=100)
    run_started_at = datetime.now()
    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        ERRORS_FILE.unlink(missing_ok=True)
        PROGRESS_FILE.unlink(missing_ok=True)

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0",
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
        }
    )
    if not args.no_proxy:
        proxy_count = load_proxies()
        terminal.info("proxy yüklendi", adet=proxy_count)

    chambers = [args.chamber] if args.chamber else parse_search_page(session)
    progress = load_progress()
    terminal.info("calisma basladi", daire=len(chambers), workers=args.workers, limit=args.limit or None)

    all_items: list[dict[str, Any]] = []
    for chamber in chambers:
        try:
            # Guvenli varsayim: stale progress nedeniyle eksik tarama olmasin diye her calistirmada sayfa 1.
            start = chamber_start_page(progress, chamber) if args.resume_listing else args.start_page
            rows = scrape_chamber_rows(
                session,
                chamber=chamber,
                start_page=start,
                progress=progress,
                limit_rows=args.limit_per_chamber,
                list_interval=args.list_interval,
            )
            all_items.extend(rows)
            terminal.info("daire tamam", daire=chamber, bulunan=len(rows))
            if args.limit and len(all_items) >= args.limit:
                all_items = all_items[: args.limit]
                break
        except Exception as exc:
            terminal.warn("daire atlandi", daire=chamber, hata=str(exc))

    if not all_items:
        terminal.warn("indirilecek kayit yok")
        return

    downloaded = 0
    skipped = 0
    duplicates = 0
    dry_runs = 0
    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [
            pool.submit(
                download_one,
                session,
                item,
                checkpoint=checkpoint,
                hash_registry=hash_registry,
                doc_interval=args.doc_interval,
                dry_run=args.dry_run,
            )
            for item in all_items
        ]
        completed = 0
        for fut in as_completed(futures):
            completed += 1
            try:
                status, _ = fut.result()
                if status == "downloaded":
                    downloaded += 1
                elif status == "duplicate":
                    duplicates += 1
                elif status == "dry_run":
                    dry_runs += 1
                else:
                    skipped += 1
            except Exception as exc:
                failed += 1
                log.error("belge indirilemedi | %s", exc)
                atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", "message": str(exc)})
            terminal.progress(
                "belgeler",
                current=completed,
                total=len(all_items),
                ok=downloaded,
                skip=skipped,
                duplicate=duplicates,
                dry_run=dry_runs,
                fail=failed,
            )

    checkpoint.flush()
    hash_registry.flush()
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    run_finished_at = datetime.now()
    write_run_summary(
        OUT_DIR,
        {
            "source": "danistay",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if failed else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {"dry_run": args.dry_run, "limit": args.limit or None, "chamber": args.chamber or None},
            "documents": {
                "discovered_total": len(all_items),
                "downloaded_ok": downloaded,
                "skipped": skipped,
                "duplicates": duplicates,
                "dry_run": dry_runs,
                "failed": failed,
            },
            "artifacts": {"errors": "errors.jsonl"},
        },
    )
    terminal.summary("tamamlandi", toplam=len(all_items), ok=downloaded, skip=skipped, duplicate=duplicates, dry_run=dry_runs, fail=failed)


if __name__ == "__main__":
    main()
