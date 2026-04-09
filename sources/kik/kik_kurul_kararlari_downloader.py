#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from specter.core import (
    Checkpoint,
    CoverageEntry,
    CoverageReport,
    HashRegistry,
    Manifest,
    metadata_json_path,
    RemovedRegistry,
    atomic_append_jsonl,
    atomic_write_bytes,
    atomic_write_json,
    build_manifest_index,
    ensure_jsonl_artifact,
    setup_logger,
    TerminalReporter,
    write_json_artifact,
    write_run_summary,
)


BASE_URL = "https://ekap.kik.gov.tr"
LIST_URL = BASE_URL + "/EKAP/Vatandas/KurulKararSorgu.aspx"

OUT_DIR = Path("data/raw/kik_kurul_kararlari")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_kik.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_kik.json")
COVERAGE_REPORT_FILE = Path("data/registry/kik_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/kik_manifest_state.json")
LOG_FILE = Path("logs/scrapers/kik_kurul_kararlari.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("KIK_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("KIK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("KIK_PAGE_DELAY", "0.2"))
RETRY_COUNT = int(os.getenv("KIK_RETRY_COUNT", "3"))

STATE_FIELD_NAMES = (
    "__EVENTTARGET",
    "__EVENTARGUMENT",
    "__LASTFOCUS",
    "__PIT",
    "__PITC",
    "__VIEWSTATE",
    "__SCROLLPOSITIONX",
    "__SCROLLPOSITIONY",
    "__VIEWSTATEENCRYPTED",
    "__EVENTVALIDATION",
)

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("kik", throttle_seconds=0.4)


@dataclass(slots=True)
class SearchPage:
    year: str
    page_number: int
    total_count: int
    total_pages: int
    items: list[dict[str, Any]]
    state_fields: dict[str, str]
    pager_targets: dict[int, str]
    next_target: str


def slugify(value: str) -> str:
    normalized = value.lower().strip()
    normalized = normalized.replace("ı", "i").replace("ğ", "g").replace("ü", "u")
    normalized = normalized.replace("ş", "s").replace("ö", "o").replace("ç", "c")
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:100] or "karar"


def tr_date_to_iso(value: str) -> str:
    raw = value.strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", raw)
    if not match:
        return raw
    day, month, year = match.groups()
    return f"{year}-{int(month):02d}-{int(day):02d}"


def karar_doc_id(karar_no: str) -> str:
    return slugify(karar_no.replace("/", "_"))


def parse_year_options(html: str) -> list[str]:
    soup = BeautifulSoup(html, "html.parser")
    select = soup.select_one('select[name="ctl00$ContentPlaceHolder1$ddlYil"]')
    years: list[str] = []
    if select is None:
        return years
    for option in select.select("option"):
        value = option.get("value", "").strip()
        if re.fullmatch(r"\d{4}", value):
            years.append(value)
    years.sort(reverse=True)
    return years


def extract_state_fields(html: str) -> dict[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    fields: dict[str, str] = {}
    for name in STATE_FIELD_NAMES:
        node = soup.select_one(f'input[name="{name}"]')
        fields[name] = node.get("value", "") if node else ""
    return fields


def parse_postback_target(href: str) -> str:
    match = re.search(r"__doPostBack\('([^']+)'", href)
    return match.group(1) if match else ""


def parse_total_count(soup: BeautifulSoup) -> int:
    text = soup.get_text(" ", strip=True)
    match = re.search(r"Toplam Kayıt Sayısı:\s*(\d+)", text)
    return int(match.group(1)) if match else 0


def parse_list_page(html: str, *, year: str, page_number: int) -> SearchPage:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("#grdKurulKararSorguSonuc")
    items: list[dict[str, Any]] = []
    pager_targets: dict[int, str] = {}
    next_target = ""

    if table is not None:
        for row in table.select("tr"):
            preview = row.select_one('a[href*="btnOnizle"]')
            cells = row.select("td")
            if preview is None or len(cells) < 6:
                continue

            karar_no = cells[1].get_text(" ", strip=True)
            karar_tarihi = cells[2].get_text(" ", strip=True)
            basvuru_sahibi = cells[3].get_text(" ", strip=True)
            ihale = cells[4].get_text(" ", strip=True)
            gundem_konusu = cells[5].get_text(" ", strip=True)
            if not karar_no:
                continue

            doc_id = karar_doc_id(karar_no)
            title = f"{karar_no} - {ihale or gundem_konusu or basvuru_sahibi}".strip(" -")
            items.append(
                {
                    "doc_id": doc_id,
                    "item_id": doc_id,
                    "year": year,
                    "page_number": page_number,
                    "karar_no": karar_no,
                    "karar_tarihi": karar_tarihi,
                    "karar_tarihi_iso": tr_date_to_iso(karar_tarihi),
                    "basvuru_sahibi": basvuru_sahibi,
                    "ihale": ihale,
                    "gundem_konusu": gundem_konusu,
                    "title": title[:220],
                    "source_url": LIST_URL,
                    "detail_event_target": parse_postback_target(preview.get("href", "")),
                    "raw_row_html": str(row),
                }
            )

        pager = table.select_one(".gridPageButtons")
        if pager is not None:
            for link in pager.select("a[href]"):
                label = link.get_text(" ", strip=True)
                target = parse_postback_target(link.get("href", ""))
                if label.isdigit():
                    pager_targets[int(label)] = target
                elif label == ">":
                    next_target = target

    total_count = parse_total_count(soup)
    rows_per_page = len(items) or 10
    total_pages = max(1, math.ceil(total_count / rows_per_page)) if total_count else (1 if items else 0)
    return SearchPage(
        year=year,
        page_number=page_number,
        total_count=total_count,
        total_pages=total_pages,
        items=items,
        state_fields=extract_state_fields(html),
        pager_targets=pager_targets,
        next_target=next_target,
    )


def dedupe_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        doc_id = str(item.get("doc_id", ""))
        if not doc_id or doc_id in seen_ids:
            continue
        seen_ids.add(doc_id)
        deduped.append(item)
    return deduped


class KikCurlClient:
    def __init__(self) -> None:
        self.temp_dir_obj = tempfile.TemporaryDirectory(prefix="specter_kik_")
        self.temp_dir = Path(self.temp_dir_obj.name)
        self.cookie_jar = self.temp_dir / "cookies.txt"

    def close(self) -> None:
        self.temp_dir_obj.cleanup()

    def _run_curl(self, *, data: str | None = None) -> str:
        command = [
            "curl.exe",
            "-L",
            "--silent",
            "--show-error",
            "--cookie-jar",
            str(self.cookie_jar),
            "--cookie",
            str(self.cookie_jar),
            "--connect-timeout",
            str(min(REQUEST_TIMEOUT, 30)),
            "--max-time",
            str(REQUEST_TIMEOUT),
        ]
        if data is not None:
            command.extend(
                [
                    "-H",
                    "Content-Type: application/x-www-form-urlencoded",
                    "--data",
                    data,
                ]
            )
        command.append(LIST_URL)

        last_error = ""
        for attempt in range(1, RETRY_COUNT + 1):
            completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if completed.returncode == 0 and completed.stdout:
                return completed.stdout
            last_error = (completed.stderr or completed.stdout or "").strip()
            if attempt >= RETRY_COUNT:
                break
            delay = round(0.75 * (2 ** (attempt - 1)), 2)
            terminal.warn("istek yeniden denenecek", deneme=attempt, bekleme=delay)
            time.sleep(delay)
        raise RuntimeError(f"KIK curl istegi basarisiz: {last_error or 'bos yanit'}")

    def fetch_initial_html(self) -> str:
        return self._run_curl()

    def post_form(self, fields: dict[str, str]) -> str:
        data = "&".join(f"{quote_plus(key)}={quote_plus(value)}" for key, value in fields.items())
        return self._run_curl(data=data)


def build_year_search_fields(state_fields: dict[str, str], *, year: str) -> dict[str, str]:
    fields = dict(state_fields)
    fields.update(
        {
            "ctl00$ContentPlaceHolder1$ddlYil": year,
            "ctl00$ContentPlaceHolder1$txtKararNo": "",
            "ctl00$ContentPlaceHolder1$etKararTarihBaslangic$EkapTakvimTextBox_etKararTarihBaslangic": "",
            "ctl00$ContentPlaceHolder1$etKararTarihBitis$EkapTakvimTextBox_etKararTarihBitis": "",
            "ctl00$ContentPlaceHolder1$txtResmiGazeteSayisi": "",
            "ctl00$ContentPlaceHolder1$etResmiGazeteTarihi$EkapTakvimTextBox_etResmiGazeteTarihi": "",
            "ctl00$ContentPlaceHolder1$txtBasvuruKonusuIhale": "",
            "ctl00$ContentPlaceHolder1$txtSikayetci": "",
            "ctl00$ContentPlaceHolder1$txtIhaleyiYapanIdare": "",
            "ctl00$ContentPlaceHolder1$txtKararMetni": "",
            "ctl00$ContentPlaceHolder1$kurulKararTip": "rbUyusmazlik",
            "__EVENTTARGET": "ctl00$ContentPlaceHolder1$btnAra",
            "__EVENTARGUMENT": "",
        }
    )
    return fields


def build_page_fields(state_fields: dict[str, str], *, year: str, target: str) -> dict[str, str]:
    fields = dict(state_fields)
    fields.update(
        {
            "ctl00$ContentPlaceHolder1$ddlYil": year,
            "ctl00$ContentPlaceHolder1$kurulKararTip": "rbUyusmazlik",
            "__EVENTTARGET": target,
            "__EVENTARGUMENT": "",
        }
    )
    return fields


def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def load_meta_payload(meta_path: Path) -> dict[str, Any]:
    if not meta_path.exists():
        return {}
    try:
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def find_existing_artifact(base_stem: str) -> Path | None:
    candidates = sorted(path for path in OUT_DIR.glob(f"{base_stem}.*") if path.is_file())
    return candidates[0] if candidates else None


def build_item_artifact(item: dict[str, Any]) -> bytes:
    row_html = item.get("raw_row_html", "")
    html = f"""<!doctype html>
<html lang="tr">
<head>
  <meta charset="utf-8" />
  <title>{item.get("title", "")}</title>
</head>
<body>
  <h1>{item.get("title", "")}</h1>
  <ul>
    <li>Yil: {item.get("year", "")}</li>
    <li>Sayfa: {item.get("page_number", "")}</li>
    <li>Karar No: {item.get("karar_no", "")}</li>
    <li>Karar Tarihi: {item.get("karar_tarihi", "")}</li>
    <li>Basvuru Sahibi: {item.get("basvuru_sahibi", "")}</li>
    <li>Ihale: {item.get("ihale", "")}</li>
    <li>Gundem Konusu: {item.get("gundem_konusu", "")}</li>
  </ul>
  <div data-source-url="{item.get("source_url", "")}">
    {row_html}
  </div>
</body>
</html>
"""
    return html.encode("utf-8")


def write_item_artifact(item: dict[str, Any], artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    final_path = OUT_DIR / f"{artifact_stem}.html"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, build_item_artifact(item))
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "kik",
        path_hint=str(final_path),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
            "saved_path": str(final_path),
            "saved_extension": ".html",
            "content_type": "text/html",
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ".html",
        "content_type": "text/html",
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    artifact_stem = f"{slugify(item.get('karar_no') or doc_id)}__{doc_id}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_status = str(meta_payload.get("artifact_status") or ("dry_run" if meta_payload.get("dry_run") else ""))
    saved_path = str(existing_artifact) if existing_artifact else str(meta_payload.get("saved_path", ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing_artifact is not None or previous_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "pdf_path": saved_path, "bytes_written": 0}

    if existing_artifact is not None and not dry_run and not hash_registry.has_changed(existing_artifact, doc_id):
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(existing_artifact),
                "saved_at": datetime.now().isoformat(),
                "artifact_status": "existing",
                "saved_extension": existing_artifact.suffix.lower(),
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "pdf_path": str(existing_artifact), "bytes_written": 0}

    if dry_run:
        payload = dict(item)
        payload.update(
            {
                "saved_path": saved_path or str(OUT_DIR / f"{artifact_stem}.html"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "pdf_path": saved_path, "bytes_written": 0}

    artifact_result = write_item_artifact(item, artifact_stem, hash_registry)
    artifact_status = str(artifact_result["status"])
    payload = dict(item)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": artifact_result.get("saved_extension", ""),
            "content_type": artifact_result.get("content_type", ""),
        }
    )
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = artifact_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = artifact_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {
        "status": artifact_status,
        "had_artifact": artifact_status == "downloaded",
        "item": item,
        "pdf_path": str(artifact_result.get("saved_path", "")),
        "bytes_written": int(artifact_result.get("bytes_written", 0)),
    }


def build_page_coverage(
    *,
    page_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_pages: set[str],
) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for page_key in sorted(page_to_items):
        items = page_to_items[page_key]
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"kik:{page_key}",
                source_label=f"KIK {page_key}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=page_key in failed_pages or any(result["status"] == "error" for result in page_results),
                extra={"processed_count": len(page_results)},
            )
        )
    for page_key in sorted(failed_pages - set(page_to_items)):
        entries.append(
            CoverageEntry(
                source_key=f"kik:{page_key}",
                source_label=f"KIK {page_key}",
                expected_count=0,
                parsed_count=0,
                fail=1,
                has_failures=True,
            )
        )
    return entries


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KIK kurul kararlari indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N karari isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--year", default="", help="Sadece belirtilen yili isle")
    return parser.parse_known_args()[0]


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.year])


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=25)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=25)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="pages")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="kik",
        unit_key="kik",
        unit_label="KIK Kurul Kararlari",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    client = KikCurlClient()
    try:
        initial_html = client.fetch_initial_html()
        years = parse_year_options(initial_html)
        if args.year:
            years = [year for year in years if year == args.year]
        if not years:
            raise RuntimeError("KIK yil listesi bos dondu")

        terminal.info("listeleme basladi", yil_sayisi=len(years), yil=args.year or "tum_yillar", workers=args.workers, dry_run=args.dry_run)
        page_to_items: dict[str, list[dict[str, Any]]] = {}
        discovered: list[dict[str, Any]] = []
        discovered_ids: set[str] = set()
        failed_pages: set[str] = set()

        base_state_fields = extract_state_fields(initial_html)
        total_units_estimate = 0
        processed_units = 0

        for year in years:
            try:
                search_html = client.post_form(build_year_search_fields(base_state_fields, year=year))
                search_page = parse_list_page(search_html, year=year, page_number=1)
            except Exception as exc:
                log.warning("KIK yil aramasi okunamadi: %s | %s", year, exc)
                write_error_event({"source": "kik", "code": "year_fetch_failed", "year": year, "message": str(exc)})
                failed_pages.add(f"{year}:page:1")
                continue

            total_units_estimate += max(search_page.total_pages, 1)
            page_key = f"{year}:page:1"
            page_items = dedupe_items(search_page.items)
            page_to_items[page_key] = page_items
            for item in page_items:
                if item["doc_id"] in discovered_ids:
                    continue
                discovered.append(item)
                discovered_ids.add(item["doc_id"])
            processed_units += 1
            terminal.progress("listeleme", current=processed_units, total=max(total_units_estimate, processed_units), yil=year, sayfa=1, bulunan=len(discovered))

            current_page = search_page
            for page_number in range(2, search_page.total_pages + 1):
                if args.limit and len(discovered) >= args.limit:
                    break
                target = current_page.pager_targets.get(page_number) or current_page.next_target
                if not target:
                    failed_pages.add(f"{year}:page:{page_number}")
                    write_error_event({"source": "kik", "code": "page_target_missing", "year": year, "page": page_number, "message": "Pager target bulunamadi"})
                    break
                time.sleep(PAGE_DELAY)
                try:
                    page_html = client.post_form(build_page_fields(current_page.state_fields, year=year, target=target))
                    current_page = parse_list_page(page_html, year=year, page_number=page_number)
                except Exception as exc:
                    log.warning("KIK sayfasi okunamadi: %s/%s | %s", year, page_number, exc)
                    write_error_event({"source": "kik", "code": "page_fetch_failed", "year": year, "page": page_number, "message": str(exc)})
                    failed_pages.add(f"{year}:page:{page_number}")
                    continue

                page_key = f"{year}:page:{page_number}"
                page_items = dedupe_items(current_page.items)
                page_to_items[page_key] = page_items
                for item in page_items:
                    if item["doc_id"] in discovered_ids:
                        continue
                    discovered.append(item)
                    discovered_ids.add(item["doc_id"])
                processed_units += 1
                terminal.progress("listeleme", current=processed_units, total=max(total_units_estimate, processed_units), yil=year, sayfa=page_number, bulunan=len(discovered))

        if args.limit:
            discovered = discovered[: args.limit]

        results: list[dict[str, Any]] = []
        if args.workers <= 1:
            for index, item in enumerate(discovered, start=1):
                try:
                    results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
                except Exception as exc:
                    log.error("KIK karar islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "kik", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": "", "bytes_written": 0})
                terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
        else:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = {
                    pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item
                    for item in discovered
                }
                completed_count = 0
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        results.append(future.result())
                    except Exception as exc:
                        log.error("KIK karar islenemedi: %s | %s", item["doc_id"], exc)
                        write_error_event({"source": "kik", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                        results.append({"status": "error", "had_artifact": False, "item": item, "pdf_path": "", "bytes_written": 0})
                    completed_count += 1
                    terminal.progress("belgeler", current=completed_count, total=len(discovered), force=completed_count == len(discovered))

        for entry in build_page_coverage(page_to_items=page_to_items, results=results, failed_pages=failed_pages):
            coverage_report.add(entry)

        checkpoint.flush()
        hash_registry.flush()
        coverage_payload = coverage_report.save()

        downloaded_ok = sum(1 for result in results if result["status"] == "downloaded")
        skipped = sum(1 for result in results if result["status"] == "skip")
        duplicates = sum(1 for result in results if result["status"] == "duplicate")
        failed = sum(1 for result in results if result["status"] == "error")
        dry_run_count = sum(1 for result in results if result["status"] == "dry_run")

        manifest_entries = [
            {
                "doc_id": item["doc_id"],
                "item_id": item["item_id"],
                "title": item["title"][:220],
                "year": item["year"],
                "karar_no": item["karar_no"],
                "karar_tarihi": item["karar_tarihi"],
                "karar_tarihi_iso": item["karar_tarihi_iso"],
                "basvuru_sahibi": item["basvuru_sahibi"],
                "ihale": item["ihale"],
                "gundem_konusu": item["gundem_konusu"],
                "source_url": item["source_url"],
                "path": f"metadata/meta_{item['doc_id']}.json",
            }
            for item in discovered
        ]

        run_finished_at = datetime.now()
        full_scope_run = is_full_scope_run(args)
        if full_scope_run:
            diff = manifest_state.diff(manifest_entries)
            for entry in diff.removed:
                removed_registry.record_removed(
                    entry["doc_id"],
                    source="kik",
                    unit_key="kik",
                    unit_label="KIK Kurul Kararlari",
                    title=entry.get("title", ""),
                )
            for entry in diff.unchanged + diff.new:
                removed_registry.record_restored(
                    entry["doc_id"],
                    source="kik",
                    unit_key="kik",
                    unit_label="KIK Kurul Kararlari",
                    title=entry.get("title", ""),
                )
            manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

        write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
        ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
        ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
        write_json_artifact(
            OUT_DIR,
            "manifest.json",
            payload=build_manifest_index(
                source="kik",
                manifest_scope="global",
                unit_type="decision",
                manifests=[
                    {
                        "unit_key": "kik",
                        "unit_label": "KIK Kurul Kararlari",
                        "document_count": len(manifest_entries),
                        "documents": manifest_entries,
                    }
                ],
                generated_at=run_finished_at.isoformat(),
            ),
        )
        write_run_summary(
            OUT_DIR,
            {
                "source": "kik",
                "run_started_at": run_started_at.isoformat(),
                "run_finished_at": run_finished_at.isoformat(),
                "status": "partial" if (failed or failed_pages) else "success",
                "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
                "mode": {"limit": args.limit or None, "dry_run": args.dry_run, "year": args.year or None},
                "scope": {
                    "unit_type": "year_page",
                    "units_total": len(page_to_items) + len(failed_pages),
                    "units_processed": len(page_to_items),
                    "units_failed": sum(1 for entry in coverage_report.entries() if entry.has_failures),
                },
                "documents": {
                    "expected_total": len(discovered),
                    "discovered_total": len(discovered),
                    "downloaded_ok": downloaded_ok,
                    "skipped": skipped + dry_run_count,
                    "duplicates": duplicates,
                    "failed": failed,
                    "bytes_written": sum(int(result.get("bytes_written", 0)) for result in results),
                },
                "coverage": {
                    "status_counts": {
                        "tam": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "tam"),
                        "eksik": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "eksik"),
                        "fazla": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "fazla"),
                        "bos_parse": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "bos_parse"),
                        "hata": sum(1 for entry in coverage_report.entries() if entry.coverage_status == "hata"),
                    }
                },
                "artifacts": {
                    "coverage_report": "coverage_report.json",
                    "errors": "errors.jsonl",
                    "removed_docs": "removed_docs.jsonl",
                    "manifest_scope": "global",
                    "manifest_state_updated": full_scope_run,
                },
            },
        )

        log.info(
            "KIK tamamlandi | karar=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s removed=%s restored=%s",
            len(discovered),
            downloaded_ok,
            skipped,
            duplicates,
            failed,
            dry_run_count,
            removed_registry.removed_count if full_scope_run else 0,
            removed_registry.restored_count if full_scope_run else 0,
        )
        terminal.summary(
            "calistirma tamamlandi",
            belgeler=len(discovered),
            ok=downloaded_ok,
            skip=skipped,
            duplicate=duplicates,
            fail=failed,
            dry_run=dry_run_count,
            sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
        )
    finally:
        client.close()


if __name__ == "__main__":
    main()
