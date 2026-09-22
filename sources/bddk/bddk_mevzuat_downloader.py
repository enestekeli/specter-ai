#!/usr/bin/env python3
"""BDDK Mevzuat İndirici

Bankacılık Düzenleme ve Denetleme Kurumu mevzuat belgelerini (PDF) indirir.

Kaynak: https://www.bddk.org.tr/Mevzuat/Liste/{liste_id}
Kapsam:
  - Liste/55: Resmi Gazetede Yayımlanan Kurul Kararları     (~500 karar)
  - Liste/56: Resmi Gazetede Yayımlanmayan Kurul Kararları  (~300 karar)
  - Liste/50: Bankacılık Kanununa İlişkin Düzenlemeler      (~19 belge)
  - Liste/51: Banka Kartları Kanununa İlişkin Düzenlemeler  (birkaç belge)
  - Liste/52: Finansal Kiralama Kanununa İlişkin Düzenlemeler
  - Liste/63: Mülga Düzenlemeler

Mimari:
  1. GET /Mevzuat/Liste/{id} → HTML → BeautifulSoup
  2. <a href="/Mevzuat/DokumanGetir/{doc_id}"> linklerini parse et
  3. Liste/55-56 için metin: "(DD.MM.YYYY - KARAR_NO) Başlık" formatı
  4. İndir: GET /Mevzuat/DokumanGetir/{doc_id} → doğrudan PDF
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import requests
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
    RemovedRegistry,
    atomic_append_jsonl,
    atomic_write_bytes,
    atomic_write_json,
    build_manifest_index,
    build_session,
    detect_download_extension,
    ensure_jsonl_artifact,
    get_thread_session,
    metadata_json_path,
    setup_logger,
    TerminalReporter,
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry

# ---------------------------------------------------------------------------
# Sabitler
# ---------------------------------------------------------------------------

BASE_URL = "https://www.bddk.org.tr"
LISTE_URL = BASE_URL + "/Mevzuat/Liste/{liste_id}"
DOWNLOAD_URL = BASE_URL + "/Mevzuat/DokumanGetir/{doc_id}"
DOKUMAN_GETIR_RE = re.compile(r"/Mevzuat/DokumanGetir/(\d+)", re.IGNORECASE)

# Liste tanımları: id, key, label, has_karar_format
# has_karar_format: Liste/55-56 için True → "(DD.MM.YYYY - NO) Başlık" parse et
LISTE_CONFIGS: list[dict[str, Any]] = [
    {
        "liste_id": 55,
        "key": "rg_karar",
        "label": "Kurul Kararları (RG'de Yayımlanan)",
        "has_karar_format": True,
    },
    {
        "liste_id": 56,
        "key": "rg_dis_karar",
        "label": "Kurul Kararları (RG'de Yayımlanmayan)",
        "has_karar_format": True,
    },
    {
        "liste_id": 50,
        "key": "bankacilik_duz",
        "label": "Bankacılık Kanununa İlişkin Düzenlemeler",
        "has_karar_format": False,
    },
    {
        "liste_id": 51,
        "key": "kart_duz",
        "label": "Banka Kartları Kanununa İlişkin Düzenlemeler",
        "has_karar_format": False,
    },
    {
        "liste_id": 52,
        "key": "finansal_duz",
        "label": "Finansal Kiralama Kanununa İlişkin Düzenlemeler",
        "has_karar_format": False,
    },
    {
        "liste_id": 63,
        "key": "mulga",
        "label": "Mülga Düzenlemeler",
        "has_karar_format": False,
    },
]

# DD.MM.YYYY - KARAR_NO formatı
_RE_KARAR = re.compile(r"^\(\s*(\d{2}\.\d{2}\.\d{4})\s*-\s*(\d+)\s*\)\s+(.+)$", re.DOTALL)

OUT_DIR = Path("data/raw/mevzuatlar/bddk_mevzuat")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_bddk.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_bddk.json")
COVERAGE_REPORT_FILE = Path("data/registry/bddk_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/bddk_manifest_state.json")
LOG_FILE = Path("logs/scrapers/bddk_mevzuat.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("BDDK_MAX_WORKERS", "3"))
REQUEST_TIMEOUT = int(os.getenv("BDDK_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("BDDK_PAGE_DELAY", "0.5"))
DOC_DELAY = float(os.getenv("BDDK_DOC_DELAY", "0.3"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("bddk", throttle_seconds=0.4)


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------

def _build_bddk_session() -> requests.Session:
    session = build_session(pool_connections=5, pool_maxsize=10)
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
        ),
        "Accept-Language": "tr-TR,tr;q=0.9",
        "Referer": BASE_URL,
    })
    return session


def get_session() -> requests.Session:
    return get_thread_session("bddk_mevzuat", builder=_build_bddk_session)


def fetch_html(url: str) -> str:
    session = get_session()
    resp = request_with_retry(
        session, "GET", url,
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=1.0,
    )
    resp.raise_for_status()
    return resp.text


# ---------------------------------------------------------------------------
# HTML parsing
# ---------------------------------------------------------------------------

def _parse_karar_text(text: str) -> tuple[str, str, str]:
    """
    "(12.03.2026 - 11428) Siemens Finansman A.Ş.'ye..." formatından
    (date_raw, karar_no, title) döner.
    """
    text = text.strip()
    m = _RE_KARAR.match(text)
    if m:
        return m.group(1), m.group(2), m.group(3).strip()
    return "", "", text


def _parse_date(date_str: str) -> str:
    """'08.03.2026' → '2026-03-08'"""
    if not date_str:
        return ""
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})", date_str.strip())
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    return date_str.strip()


def parse_liste_items(
    html: str,
    *,
    liste_config: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    HTML'den /Mevzuat/DokumanGetir/{id} linklerini parse eder.
    Her benzersiz doc_id için bir item döner.
    """
    soup = BeautifulSoup(html, "html.parser")
    seen_doc_ids: set[str] = set()
    items: list[dict[str, Any]] = []

    liste_id = liste_config["liste_id"]
    key = liste_config["key"]
    label = liste_config["label"]
    has_karar_format = liste_config["has_karar_format"]

    for tag in soup.find_all("a", href=DOKUMAN_GETIR_RE):
        href = tag.get("href", "")
        m = DOKUMAN_GETIR_RE.search(href)
        if not m:
            continue
        doc_id = m.group(1)
        if doc_id in seen_doc_ids:
            continue
        seen_doc_ids.add(doc_id)

        raw_text = tag.get_text(separator=" ", strip=True)

        if has_karar_format:
            date_raw, karar_no, title = _parse_karar_text(raw_text)
        else:
            date_raw, karar_no, title = "", "", raw_text

        # İkon linkleri: genellikle içi boş ya da sadece img içerir
        if not title:
            title = raw_text

        items.append({
            "item_id": f"bddk_{doc_id}",
            "doc_id": f"bddk_{doc_id}",
            "doc_id_raw": doc_id,
            "liste_id": liste_id,
            "liste_key": key,
            "liste_label": label,
            "karar_no": karar_no,
            "date_raw": date_raw,
            "date": _parse_date(date_raw),
            "title": title,
            "pdf_url": DOWNLOAD_URL.format(doc_id=doc_id),
        })

    return items


# ---------------------------------------------------------------------------
# Listeleme
# ---------------------------------------------------------------------------

def collect_liste_items(
    liste_config: dict[str, Any],
    *,
    liste_filter: int = 0,
) -> list[dict[str, Any]]:
    if liste_filter and liste_config["liste_id"] != liste_filter:
        return []

    url = LISTE_URL.format(liste_id=liste_config["liste_id"])
    terminal.info("liste taranıyor", liste=liste_config["key"], url=url)

    try:
        html = fetch_html(url)
    except Exception as exc:
        log.error("Liste HTML alınamadı: %s | %s", liste_config["key"], exc)
        return []

    items = parse_liste_items(html, liste_config=liste_config)
    terminal.info(
        "liste tarandı",
        liste=liste_config["key"],
        bulunan=len(items),
    )
    return items


# ---------------------------------------------------------------------------
# İndirme
# ---------------------------------------------------------------------------

def write_error_event(event: dict[str, Any]) -> None:
    ERRORS_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_append_jsonl(ERRORS_FILE, {"timestamp": datetime.now().isoformat(), "level": "error", **event})


def find_existing_artifact(doc_id_raw: str) -> Path | None:
    candidates = sorted(p for p in OUT_DIR.glob(f"bddk_{doc_id_raw}.*") if p.is_file())
    return candidates[0] if candidates else None


def download_doc(
    item: dict[str, Any],
    *,
    hash_registry: HashRegistry,
) -> dict[str, Any]:
    session = get_session()
    time.sleep(DOC_DELAY)
    resp = request_with_retry(
        session, "GET", item["pdf_url"],
        timeout=REQUEST_TIMEOUT, max_retries=3, backoff_base=1.0,
        stream=True,
    )
    resp.raise_for_status()
    content = resp.content
    ext = detect_download_extension(content, resp.headers.get("content-type", ""), item["pdf_url"]) or ".pdf"
    artifact_stem = f"bddk_{item['doc_id_raw']}"
    final_path = OUT_DIR / f"{artifact_stem}{ext}"
    temp_path = final_path.with_suffix(ext + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path, item["doc_id"], "bddk", path_hint=str(final_path),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": ext,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": ext,
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    doc_id = item["doc_id"]
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    existing = find_existing_artifact(item["doc_id_raw"])

    meta: dict[str, Any] = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    prev_status = str(meta.get("artifact_status") or ("dry_run" if meta.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing or prev_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing is not None, "item": item, "bytes_written": 0}

    if existing and not dry_run and not hash_registry.has_changed(existing, doc_id):
        payload = {**item, "saved_path": str(existing), "saved_at": datetime.now().isoformat(),
                   "artifact_status": "existing", "saved_extension": existing.suffix}
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=True)
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    if dry_run:
        artifact_stem = f"bddk_{item['doc_id_raw']}"
        payload = {**item, "saved_path": str(OUT_DIR / f"{artifact_stem}.pdf"),
                   "saved_at": datetime.now().isoformat(), "dry_run": True}
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    try:
        dl = download_doc(item, hash_registry=hash_registry)
    except Exception as exc:
        log.error("Belge indirilemedi: %s | %s", doc_id, exc)
        write_error_event({
            "source": "bddk", "code": "download_failed",
            "doc_id": doc_id, "pdf_url": item.get("pdf_url", ""),
            "message": str(exc),
        })
        return {"status": "error", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_status = dl["status"]
    payload = {**item, "saved_path": dl.get("saved_path", ""), "saved_at": datetime.now().isoformat(),
               "artifact_status": artifact_status, "saved_extension": dl.get("saved_extension", "")}
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = dl.get("duplicate_of_item_id", "")

    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {
        "status": artifact_status,
        "had_artifact": artifact_status == "downloaded",
        "item": item,
        "bytes_written": int(dl.get("bytes_written", 0)),
    }


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------

def build_coverage(
    *,
    liste_to_items: dict[str, list[dict[str, Any]]],
    results: list[dict[str, Any]],
    failed_listeler: set[str],
) -> list[CoverageEntry]:
    result_by_id = {r["item"]["doc_id"]: r for r in results if r.get("item")}
    entries: list[CoverageEntry] = []

    for cfg in LISTE_CONFIGS:
        key = cfg["key"]
        items = liste_to_items.get(key, [])
        page_results = [result_by_id[i["doc_id"]] for i in items if i["doc_id"] in result_by_id]
        entries.append(CoverageEntry(
            source_key=f"bddk:{key}",
            source_label=f"BDDK {cfg['label']}",
            expected_count=len(items),
            parsed_count=len(items),
            ok=sum(1 for r in page_results if r["status"] == "downloaded"),
            skip=sum(1 for r in page_results if r["status"] in {"skip", "dry_run"}),
            duplicate=sum(1 for r in page_results if r["status"] == "duplicate"),
            fail=sum(1 for r in page_results if r["status"] == "error"),
            has_failures=key in failed_listeler or any(r["status"] == "error" for r in page_results),
            extra={"liste_id": cfg["liste_id"], "belge_sayisi": len(items)},
        ))

    return entries


# ---------------------------------------------------------------------------
# Argparse + main
# ---------------------------------------------------------------------------

def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.liste])


def parse_args() -> argparse.Namespace:
    liste_ids = [cfg["liste_id"] for cfg in LISTE_CONFIGS]
    parser = argparse.ArgumentParser(description="BDDK mevzuat indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N belgeyi işle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS)
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry'yi sıfırla")
    parser.add_argument(
        "--liste", type=int, default=0,
        choices=[0] + liste_ids,
        help=f"Sadece belirtilen liste id'yi işle: {liste_ids}",
    )
    return parser.parse_known_args()[0]


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=50)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=50)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="listeler")
    manifest_state = Manifest(
        MANIFEST_STATE_FILE,
        source="bddk",
        unit_key="bddk",
        unit_label="BDDK Mevzuat",
    )
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    terminal.info(
        "listeleme basladi",
        liste=args.liste or "tumu",
        workers=args.workers,
        dry_run=args.dry_run,
        limit=args.limit or None,
    )

    # --- Listeleme ---
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    liste_to_items: dict[str, list[dict[str, Any]]] = {}
    failed_listeler: set[str] = set()

    for cfg in LISTE_CONFIGS:
        if args.liste and cfg["liste_id"] != args.liste:
            continue
        time.sleep(PAGE_DELAY)
        try:
            items = collect_liste_items(cfg, liste_filter=args.liste)
        except Exception as exc:
            log.error("Liste tarama başarısız: %s | %s", cfg["key"], exc)
            write_error_event({"source": "bddk", "code": "liste_failed",
                               "liste": cfg["key"], "message": str(exc)})
            failed_listeler.add(cfg["key"])
            continue

        liste_to_items[cfg["key"]] = items
        for item in items:
            if item["doc_id"] not in discovered_ids:
                discovered.append(item)
                discovered_ids.add(item["doc_id"])

        if args.limit and len(discovered) >= args.limit:
            break

    if args.limit:
        discovered = discovered[: args.limit]

    terminal.info(
        "listeleme tamamlandi",
        bulunan=len(discovered),
        liste_sayisi=len(liste_to_items),
        basarisiz=len(failed_listeler),
    )

    # --- Belge indirme ---
    results: list[dict[str, Any]] = []

    if args.workers <= 1:
        for idx, item in enumerate(discovered, 1):
            try:
                results.append(
                    process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run)
                )
            except Exception as exc:
                log.error("Item işlenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({
                    "source": "bddk", "code": "item_process_failed",
                    "doc_id": item["doc_id"], "message": str(exc),
                })
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress(
                "belgeler",
                current=idx,
                total=len(discovered),
                force=idx == len(discovered),
                durum=results[-1]["status"],
            )
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(
                    process_item, item,
                    checkpoint=checkpoint,
                    hash_registry=hash_registry,
                    dry_run=args.dry_run,
                ): item
                for item in discovered
            }
            completed = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("Item işlenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({
                        "source": "bddk", "code": "item_process_failed",
                        "doc_id": item["doc_id"], "message": str(exc),
                    })
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress(
                    "belgeler",
                    current=completed,
                    total=len(discovered),
                    force=completed == len(discovered),
                )

    # --- Coverage ---
    for entry in build_coverage(
        liste_to_items=liste_to_items,
        results=results,
        failed_listeler=failed_listeler,
    ):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for r in results if r["status"] == "downloaded")
    skipped = sum(1 for r in results if r["status"] == "skip")
    duplicates = sum(1 for r in results if r["status"] == "duplicate")
    failed = sum(1 for r in results if r["status"] == "error")
    dry_run_count = sum(1 for r in results if r["status"] == "dry_run")
    bytes_written = sum(int(r.get("bytes_written", 0)) for r in results)

    # --- Manifest ---
    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"],
            "liste_id": item["liste_id"],
            "liste_key": item["liste_key"],
            "liste_label": item["liste_label"],
            "karar_no": item["karar_no"],
            "date": item["date"],
            "pdf_url": item["pdf_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in discovered
    ]

    run_finished_at = datetime.now()
    full_scope = is_full_scope_run(args)

    if full_scope:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(
                entry["doc_id"], source="bddk", unit_key="bddk",
                unit_label="BDDK Mevzuat", title=entry.get("title", ""),
            )
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(
                entry["doc_id"], source="bddk", unit_key="bddk",
                unit_label="BDDK Mevzuat", title=entry.get("title", ""),
            )
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    # --- Artifact dosyaları ---
    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="bddk",
            manifest_scope="global",
            unit_type="decision",
            manifests=[{
                "unit_key": "bddk",
                "unit_label": "BDDK Mevzuat",
                "document_count": len(manifest_entries),
                "documents": manifest_entries,
            }],
            generated_at=run_finished_at.isoformat(),
        ),
    )

    status = "partial" if (failed or failed_listeler) else "success"
    write_run_summary(
        OUT_DIR,
        {
            "source": "bddk",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": status,
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "liste": args.liste or None,
            },
            "scope": {
                "unit_type": "liste",
                "units_total": len(liste_to_items) + len(failed_listeler),
                "units_processed": len(liste_to_items),
                "units_failed": len(failed_listeler),
            },
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "bytes_written": bytes_written,
            },
            "coverage": {
                "status_counts": {
                    "tam": sum(1 for e in coverage_report.entries() if e.coverage_status == "tam"),
                    "eksik": sum(1 for e in coverage_report.entries() if e.coverage_status == "eksik"),
                    "fazla": sum(1 for e in coverage_report.entries() if e.coverage_status == "fazla"),
                    "bos_parse": sum(1 for e in coverage_report.entries() if e.coverage_status == "bos_parse"),
                    "hata": sum(1 for e in coverage_report.entries() if e.coverage_status == "hata"),
                },
            },
            "artifacts": {
                "coverage_report": "coverage_report.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "global",
                "manifest_state_updated": full_scope,
            },
        },
    )

    log.info(
        "BDDK tamamlandi | belge=%s ok=%s skip=%s dup=%s fail=%s dry=%s bytes=%s",
        len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count, bytes_written,
    )
    terminal.summary(
        "calistirma tamamlandi",
        belge=len(discovered),
        ok=downloaded_ok,
        skip=skipped,
        duplicate=duplicates,
        fail=failed,
        dry_run=dry_run_count,
        sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3),
    )


if __name__ == "__main__":
    main()
