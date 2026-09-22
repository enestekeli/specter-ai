#!/usr/bin/env python3
"""Resmi Gazete arsiv gunluk issue ve belge indirici."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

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
    TerminalReporter,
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
    write_json_artifact,
    write_run_summary,
)
from specter.core.http import request_with_retry


BASE_URL = "https://www.resmigazete.gov.tr"
OUT_DIR = Path("data/raw/mevzuatlar/resmi_gazete")
CHECKPOINT_FILE = Path("data/registry/.checkpoint_resmi_gazete.json")
HASH_REGISTRY_FILE = Path("data/registry/.hash_registry_resmi_gazete.json")
COVERAGE_REPORT_FILE = Path("data/registry/resmi_gazete_coverage_report.json")
MANIFEST_STATE_FILE = Path("data/registry/resmi_gazete_manifest_state.json")
LOG_FILE = Path("logs/scrapers/resmi_gazete_arsivi.log")
ERRORS_FILE = OUT_DIR / "errors.jsonl"
REMOVED_DOCS_FILE = OUT_DIR / "removed_docs.jsonl"
METADATA_DIR = OUT_DIR / "metadata"

MAX_WORKERS = int(os.getenv("RESMI_GAZETE_MAX_WORKERS", "4"))
REQUEST_TIMEOUT = int(os.getenv("RESMI_GAZETE_TIMEOUT", "60"))
PAGE_DELAY = float(os.getenv("RESMI_GAZETE_PAGE_DELAY", "0.1"))
DOC_DELAY = float(os.getenv("RESMI_GAZETE_DOC_DELAY", "0.08"))

log = setup_logger(__name__, log_file=LOG_FILE)
terminal = TerminalReporter("resmi_gazete", throttle_seconds=0.4)


def _build_session() -> requests.Session:
    session = build_session(pool_connections=6, pool_maxsize=12)
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Referer": BASE_URL + "/",
        }
    )
    return session


def get_session() -> requests.Session:
    return get_thread_session("resmi_gazete_arsivi", builder=_build_session)


def slugify(value: str) -> str:
    normalized = value.lower().strip()
    normalized = normalized.translate(str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU"))
    normalized = re.sub(r"[^a-z0-9]+", "_", normalized)
    return normalized.strip("_")[:120] or "dokuman"


def normalize_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def repair_mojibake(value: str) -> str:
    if not value:
        return ""
    if any(token in value for token in ("Ã", "Ä", "Å", "Þ", "Ð", "ý", "â", "€™", "€œ", "€", "PERÅ", "YÃ", "SayÄ")):
        for source_encoding in ("latin1", "cp1254"):
            try:
                repaired = value.encode(source_encoding).decode("utf-8")
                if repaired != value:
                    return repaired
            except Exception:
                continue
    return value


LEGAL_DOC_TOKENS = (
    "kanun",
    "cumhurbaskani karari",
    "cumhurbaskanligi kararnamesi",
    "yonetmelik",
    "teblig",
    "genelge",
    "esaslar",
)

REPEAL_PATTERNS = (
    r"yururlukten\s+kaldirilmasina\s+dair",
    r"yururlukten\s+kaldirilmistir",
    r"mulgadir",
    r"mulga",
    r"ilga",
)

AMENDMENT_PATTERNS = (
    r"degisiklik\s+yapilmasina\s+dair",
    r"degisiklik\s+yapilmasi\s+hakkinda",
    r"degistirilmesine\s+dair",
    r"degisiklik",
)

MADDE_SPLIT_RE = re.compile(r"(?<!GECICI\s)(?<!EK\s)\bMADDE\s+\d+\s*[-–]\s*", re.IGNORECASE)

RE_TARGET_WITH_RG = re.compile(
    r"(?P<rg_tarih>\d{1,2}(?:/\d{1,2}/\d{4}|\s+\d{1,2}\s+\d{4}))\s+tarihli\s+ve\s+(?P<rg_sayi>\d+)\s+sayili\s+resmi\s+gazete(?:\s+de|de)?\s+yayimlanan\s+(?P<target>.+?)\s+(?P<madde>(?:gecici\s+\d+|ek\s+\d+|\d+))\s+\w+\s+madd",
    re.IGNORECASE | re.DOTALL,
)
RE_TARGET_SAME_DOC = re.compile(
    r"ayni\s+(?P<target_tur>kanunun|kanunu|yonetmeligin|yonetmeligi|tebligin|tebligi|kararin|karari)\s+(?P<madde>(?:gecici\s+\d+|ek\s+\d+|\d+))\s+\w+\s+madd",
    re.IGNORECASE | re.DOTALL,
)
RE_INSERTED_ARTICLE = re.compile(r"\b(?P<kind>gecici\s+madde|ek\s+madde|madde)\s+(?P<num>\d+)\b", re.IGNORECASE)
RE_PARAGRAPH = re.compile(r"\b(?P<paragraph>(?:birinci|ikinci|ucuncu|dorduncu|besinci|altinci|yedinci|sekizinci|dokuzuncu|onuncu))\s+fikras", re.IGNORECASE)
RE_BEND = re.compile(r"\b(?P<bend>[a-zçğıöşü])\s+bend(?:i|inde|inin)?", re.IGNORECASE)
RE_REPEAL_MADDE = re.compile(
    r"(?P<kanun_no>\d+)\s+sayili\s+(?P<target>.+?)\s+(?P<madde>(?:gecici\s+\d+|ek\s+\d+|\d+))\s+\w+\s+maddesi(?:nin)?(?:\s+\w+\s+fikrasi(?:nin)?)?.{0,80}?(?:yururlukten\s+kaldirilmistir|mulgadir|mulga\s+edilmistir)",
    re.IGNORECASE | re.DOTALL,
)
RE_REPEAL_ALL = re.compile(
    r"(?P<kanun_no>\d+)\s+sayili\s+(?P<target>.+?)\s+(?:kanunu|yonetmeligi|tebligi).{0,40}?(?:tamamen\s+)?(?:yururlukten\s+kaldirilmistir|mulgadir|mulga\s+edilmistir)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(slots=True)
class ChangeFinding:
    finding_type: str
    operation: str
    source_doc_id: str
    issue_date: str
    issue_number: str
    source_title: str
    target_name: str = ""
    target_law_no: str = ""
    target_article: str = ""
    target_paragraph: str = ""
    target_bend: str = ""
    target_rg_date: str = ""
    target_rg_no: str = ""
    snippet: str = ""


def build_daily_url(issue_date: date) -> str:
    return f"{BASE_URL}/eskiler/{issue_date:%Y}/{issue_date:%m}/{issue_date:%Y%m%d}.htm"


def iter_dates(start_date: date, end_date: date) -> list[date]:
    step = timedelta(days=1)
    current = start_date
    values: list[date] = []
    while current <= end_date:
        values.append(current)
        current += step
    return values


def fetch_text(url: str, *, encoding: str = "windows-1254") -> str:
    session = get_session()
    response = request_with_retry(
        session,
        "GET",
        url,
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        retry_statuses={429, 500, 502, 503, 504},
    )
    if response.status_code == 404:
        return ""
    response.raise_for_status()
    response.encoding = encoding
    return repair_mojibake(response.text)


def parse_issue_meta(html: str) -> dict[str, str]:
    html = repair_mojibake(html)
    plain_text = normalize_space(BeautifulSoup(html, "html.parser").get_text(" ", strip=True))
    header_match = re.search(r"(\d{1,2}\s+\w+\s+\d{4})\s+Tarihli ve\s+(\d+)\s+Sayılı\s+Resm", plain_text, re.I)
    if header_match:
        return {"issue_label": normalize_space(repair_mojibake(header_match.group(1))), "issue_number": header_match.group(2)}
    return {"issue_label": "", "issue_number": ""}


def classify_href(href: str) -> str:
    href_low = href.lower()
    if href_low.endswith(".pdf"):
        return "pdf"
    if href_low.endswith(".htm") or href_low.endswith(".html"):
        return "html"
    return "other"


def classify_change_kind(title: str, *, category: str = "belge") -> tuple[str, str]:
    if category == "gunluk_sayi":
        return "gunluk_sayi", "Gunluk Sayi"
    normalized = slugify(title).replace("_", " ")
    if any(re.search(pattern, normalized, flags=re.I) for pattern in REPEAL_PATTERNS):
        return "yururlukten_kaldirma", "Yururlukten Kaldirma / Mulga"
    if any(re.search(pattern, normalized, flags=re.I) for pattern in AMENDMENT_PATTERNS):
        return "degisiklik", "Degisiklik"
    if any(token in normalized for token in LEGAL_DOC_TOKENS):
        return "yeni_mevzuat", "Yeni Mevzuat"
    return "diger", "Diger"


def build_change_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    buckets: dict[str, list[dict[str, Any]]] = {
        "gunluk_sayi": [],
        "yeni_mevzuat": [],
        "degisiklik": [],
        "yururlukten_kaldirma": [],
        "diger": [],
    }
    for item in items:
        buckets.setdefault(item["change_kind"], []).append(
            {
                "doc_id": item["doc_id"],
                "title": item["title"],
                "issue_date": item["issue_date"],
                "issue_number": item.get("issue_number", ""),
                "download_url": item["download_url"],
                "category": item["category"],
                "record_type": item["record_type"],
            }
        )
    return {
        "source": "resmi_gazete",
        "generated_at": datetime.now().isoformat(),
        "counts": {key: len(value) for key, value in buckets.items()},
        "documents": buckets,
    }


def build_change_findings_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    for item in items:
        findings.extend(item.get("change_findings", []))
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding["operation"]] = counts.get(finding["operation"], 0) + 1
    return {
        "source": "resmi_gazete",
        "generated_at": datetime.now().isoformat(),
        "finding_count": len(findings),
        "operation_counts": counts,
        "findings": findings,
    }


def build_norm_fingerprint(*, target_name: str, target_rg_no: str = "", target_rg_date: str = "", target_law_no: str = "") -> str:
    base_parts = [
        slugify(normalize_legal_text(target_name)),
        slugify(normalize_legal_text(target_rg_no)),
        slugify(normalize_legal_text(target_rg_date)),
        slugify(normalize_legal_text(target_law_no)),
    ]
    cleaned_parts = [part for part in base_parts if part and part != "dokuman"]
    return "__".join(cleaned_parts) or "unknown_norm"


def build_change_bundles_summary(items: list[dict[str, Any]]) -> dict[str, Any]:
    bundles: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for item in items:
        for finding in item.get("change_findings", []):
            if finding.get("finding_type") != "amendment":
                continue
            norm_fingerprint = build_norm_fingerprint(
                target_name=finding.get("target_name", ""),
                target_rg_no=finding.get("target_rg_no", ""),
                target_rg_date=finding.get("target_rg_date", ""),
                target_law_no=finding.get("target_law_no", ""),
            )
            key = (
                norm_fingerprint,
                finding.get("issue_date", ""),
            )
            bundle = bundles.setdefault(
                key,
                {
                    "norm_fingerprint": norm_fingerprint,
                    "target_name": finding.get("target_name", ""),
                    "target_rg_no": finding.get("target_rg_no", ""),
                    "target_rg_date": finding.get("target_rg_date", ""),
                    "issue_date": finding.get("issue_date", ""),
                    "issue_number": finding.get("issue_number", ""),
                    "source_doc_ids": [],
                    "source_titles": [],
                    "operations": [],
                    "articles": [],
                    "paragraphs": [],
                    "bends": [],
                    "finding_count": 0,
                },
            )
            bundle["finding_count"] += 1
            if finding.get("source_doc_id") and finding["source_doc_id"] not in bundle["source_doc_ids"]:
                bundle["source_doc_ids"].append(finding["source_doc_id"])
            if finding.get("source_title") and finding["source_title"] not in bundle["source_titles"]:
                bundle["source_titles"].append(finding["source_title"])
            if finding.get("operation") and finding["operation"] not in bundle["operations"]:
                bundle["operations"].append(finding["operation"])
            if finding.get("target_article") and finding["target_article"] not in bundle["articles"]:
                bundle["articles"].append(finding["target_article"])
            if finding.get("target_paragraph") and finding["target_paragraph"] not in bundle["paragraphs"]:
                bundle["paragraphs"].append(finding["target_paragraph"])
            if finding.get("target_bend") and finding["target_bend"] not in bundle["bends"]:
                bundle["bends"].append(finding["target_bend"])

    bundle_list = sorted(
        bundles.values(),
        key=lambda bundle: (
            bundle["issue_date"],
            bundle["norm_fingerprint"],
            bundle["target_name"],
            ",".join(bundle["articles"]),
        ),
    )
    operation_counts: dict[str, int] = {}
    for bundle in bundle_list:
        for operation in bundle["operations"]:
            operation_counts[operation] = operation_counts.get(operation, 0) + 1
    return {
        "source": "resmi_gazete",
        "generated_at": datetime.now().isoformat(),
        "bundle_count": len(bundle_list),
        "operation_bundle_counts": operation_counts,
        "bundles": bundle_list,
    }


def build_norm_timeline_summary(change_bundles_payload: dict[str, Any]) -> dict[str, Any]:
    timelines: dict[str, dict[str, Any]] = {}
    for bundle in change_bundles_payload.get("bundles", []):
        fingerprint = bundle.get("norm_fingerprint", "")
        if not fingerprint:
            continue
        timeline = timelines.setdefault(
            fingerprint,
            {
                "norm_fingerprint": fingerprint,
                "target_name": bundle.get("target_name", ""),
                "target_rg_no": bundle.get("target_rg_no", ""),
                "target_rg_date": bundle.get("target_rg_date", ""),
                "timeline_count": 0,
                "issue_dates": [],
                "operations": [],
                "articles": [],
                "events": [],
            },
        )
        timeline["timeline_count"] += 1
        if bundle.get("issue_date") and bundle["issue_date"] not in timeline["issue_dates"]:
            timeline["issue_dates"].append(bundle["issue_date"])
        for key, target in (("operations", "operations"), ("articles", "articles")):
            for value in bundle.get(target, []):
                if value not in timeline[key]:
                    timeline[key].append(value)
        timeline["events"].append(
            {
                "issue_date": bundle.get("issue_date", ""),
                "issue_number": bundle.get("issue_number", ""),
                "source_doc_ids": bundle.get("source_doc_ids", []),
                "operations": bundle.get("operations", []),
                "articles": bundle.get("articles", []),
                "paragraphs": bundle.get("paragraphs", []),
                "bends": bundle.get("bends", []),
                "finding_count": bundle.get("finding_count", 0),
            }
        )

    timeline_list = sorted(timelines.values(), key=lambda timeline: (timeline["target_name"], timeline["target_rg_no"], timeline["target_rg_date"]))
    for timeline in timeline_list:
        timeline["events"].sort(key=lambda event: (event["issue_date"], ",".join(event["source_doc_ids"])))
        timeline["issue_dates"].sort()
        timeline["ilk_goruldu"] = timeline["issue_dates"][0] if timeline["issue_dates"] else ""
        timeline["son_goruldu"] = timeline["issue_dates"][-1] if timeline["issue_dates"] else ""
        timeline["degisim_sayisi"] = len(timeline["events"])
        timeline["benzersiz_operasyon_sayisi"] = len(timeline["operations"])
        last_event = timeline["events"][-1] if timeline["events"] else {}
        last_articles = ", ".join(last_event.get("articles", [])) or "-"
        last_ops = ", ".join(last_event.get("operations", [])) or "-"
        timeline["son_olay_ozeti"] = f"{timeline['son_goruldu']} | {last_ops} | maddeler: {last_articles}"
        if timeline["degisim_sayisi"] >= 3 or timeline["benzersiz_operasyon_sayisi"] >= 4:
            timeline["risk_sinyali"] = "yuksek"
        elif any(op in {"yururlukten_kaldirma", "tum_norm_yururlukten_kaldirma"} for op in timeline["operations"]) or timeline["degisim_sayisi"] >= 2:
            timeline["risk_sinyali"] = "orta"
        else:
            timeline["risk_sinyali"] = "dusuk"
    return {
        "source": "resmi_gazete",
        "generated_at": datetime.now().isoformat(),
        "timeline_count": len(timeline_list),
        "timelines": timeline_list,
    }


def build_norm_watchlist_summary(norm_timeline_payload: dict[str, Any]) -> dict[str, Any]:
    watchlist = [
        {
            "norm_fingerprint": timeline.get("norm_fingerprint", ""),
            "target_name": timeline.get("target_name", ""),
            "target_rg_no": timeline.get("target_rg_no", ""),
            "target_rg_date": timeline.get("target_rg_date", ""),
            "ilk_goruldu": timeline.get("ilk_goruldu", ""),
            "son_goruldu": timeline.get("son_goruldu", ""),
            "degisim_sayisi": timeline.get("degisim_sayisi", 0),
            "benzersiz_operasyon_sayisi": timeline.get("benzersiz_operasyon_sayisi", 0),
            "son_olay_ozeti": timeline.get("son_olay_ozeti", ""),
            "risk_sinyali": timeline.get("risk_sinyali", ""),
        }
        for timeline in norm_timeline_payload.get("timelines", [])
        if timeline.get("risk_sinyali") in {"orta", "yuksek"}
    ]
    counts = {"orta": 0, "yuksek": 0}
    for item in watchlist:
        counts[item["risk_sinyali"]] = counts.get(item["risk_sinyali"], 0) + 1
    return {
        "source": "resmi_gazete",
        "generated_at": datetime.now().isoformat(),
        "watch_count": len(watchlist),
        "risk_counts": counts,
        "watchlist": watchlist,
    }


def normalize_legal_text(value: str) -> str:
    normalized = repair_mojibake(value).lower().strip()
    normalized = normalized.translate(str.maketrans("çğıöşüâîûÇĞİÖŞÜÂÎÛ", "cgiosuaiuCGIOSUAIU"))
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return normalize_space(normalized)


def parse_madde_listesi(madde_str: str) -> list[str]:
    results: list[str] = []
    normalized = normalize_legal_text(madde_str)
    for match in re.findall(r"gecici\s+(\d+)", normalized, re.IGNORECASE):
        results.append(f"gecici_{match}")
    for match in re.findall(r"ek\s+(\d+)", normalized, re.IGNORECASE):
        results.append(f"ek_{match}")
    cleaned = re.sub(r"\b(?:gecici|ek)\s+\d+\b", "", normalized, flags=re.IGNORECASE)
    results.extend(re.findall(r"\b(\d+)\b", cleaned))
    return sorted(set(results), key=lambda x: (0 if x.startswith("gecici") else 1 if x.startswith("ek") else 2, x))


def extract_plain_text_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    return normalize_space(repair_mojibake(soup.get_text(" ", strip=True)))


def iter_madde_blocks(text: str) -> list[str]:
    normalized = repair_mojibake(text)
    parts = MADDE_SPLIT_RE.split(normalized)
    return [normalize_space(part) for part in parts[1:] if normalize_space(part)]


def _clean_target_name(value: str) -> str:
    cleaned = normalize_space(value)
    cleaned = re.sub(r"\s+(kanunun|kanunu|yonetmeligin|yonetmeligi|tebligin|tebligi|kararin|karari)$", "", normalize_legal_text(cleaned), flags=re.I)
    return normalize_space(cleaned)


def infer_inserted_article(block_normalized: str) -> tuple[str, str]:
    match = RE_INSERTED_ARTICLE.search(block_normalized)
    if not match:
        return "", ""
    kind = normalize_space(match.group("kind"))
    number = match.group("num")
    if kind.startswith("gecici"):
        return f"gecici_{number}", "gecici_madde_eklendi"
    if kind.startswith("ek"):
        return f"ek_{number}", "ek_madde_eklendi"
    return number, "madde_veya_fikra_eklendi"


def infer_target_paragraph(block_normalized: str) -> str:
    match = RE_PARAGRAPH.search(block_normalized)
    if not match:
        return ""
    return normalize_space(match.group("paragraph"))


def infer_target_bend(block_normalized: str) -> str:
    match = RE_BEND.search(block_normalized)
    if not match:
        return ""
    return normalize_space(match.group("bend"))


def infer_amendment_operation(block_normalized: str, inserted_operation: str) -> str:
    if "eklenmistir" in block_normalized:
        if inserted_operation:
            return inserted_operation
        if infer_target_bend(block_normalized):
            return "bent_eklendi"
        if "fikra" in block_normalized:
            return "fikra_eklendi"
        return "madde_veya_fikra_eklendi"
    if "degistirilmistir" in block_normalized:
        if "ibaresi" in block_normalized:
            return "ibare_degisti"
        if infer_target_bend(block_normalized):
            return "bent_degisti"
        if "fikra" in block_normalized:
            return "fikra_degisti"
        if "madde" in block_normalized:
            return "madde_degisti"
        return "madde_veya_ibare_degisti"
    if "yururlukten kaldir" in block_normalized or "mulgadir" in block_normalized:
        return "yururlukten_kaldirma"
    return ""


def analyze_document_changes(item: dict[str, Any], document_text: str) -> list[dict[str, Any]]:
    findings: list[ChangeFinding] = []
    previous_target_name = ""
    previous_rg_date = ""
    previous_rg_no = ""
    blocks = iter_madde_blocks(document_text)

    for block in blocks:
        normalized = normalize_legal_text(block)
        inserted_article, inserted_operation = infer_inserted_article(normalized)
        target_paragraph = infer_target_paragraph(normalized)
        target_bend = infer_target_bend(normalized)

        repeal_match = RE_REPEAL_MADDE.search(normalized)
        if repeal_match:
            findings.append(
                ChangeFinding(
                    finding_type="repeal",
                    operation="yururlukten_kaldirma",
                    source_doc_id=item["doc_id"],
                    issue_date=item["issue_date"],
                    issue_number=item.get("issue_number", ""),
                    source_title=item["title"],
                    target_name=_clean_target_name(repeal_match.group("target")),
                    target_law_no=repeal_match.group("kanun_no"),
                    target_article=normalize_space(repeal_match.group("madde")).replace(" ", "_"),
                    snippet=normalize_space(block)[:280],
                )
            )
            continue

        repeal_all_match = RE_REPEAL_ALL.search(normalized)
        if repeal_all_match:
            findings.append(
                ChangeFinding(
                    finding_type="repeal",
                    operation="tum_norm_yururlukten_kaldirma",
                    source_doc_id=item["doc_id"],
                    issue_date=item["issue_date"],
                    issue_number=item.get("issue_number", ""),
                    source_title=item["title"],
                    target_name=_clean_target_name(repeal_all_match.group("target")),
                    target_law_no=repeal_all_match.group("kanun_no"),
                    snippet=normalize_space(block)[:280],
                )
            )
            continue

        target_match = RE_TARGET_WITH_RG.search(normalized)
        if target_match:
            previous_target_name = _clean_target_name(target_match.group("target"))
            previous_rg_date = target_match.group("rg_tarih")
            previous_rg_no = target_match.group("rg_sayi")
            target_article = normalize_space(target_match.group("madde")).replace(" ", "_")
        else:
            same_doc_match = RE_TARGET_SAME_DOC.search(normalized)
            if same_doc_match:
                target_article = normalize_space(same_doc_match.group("madde")).replace(" ", "_")
            elif inserted_article and previous_target_name:
                target_article = inserted_article
            else:
                continue

        operation = infer_amendment_operation(normalized, inserted_operation)
        if not operation:
            continue

        findings.append(
            ChangeFinding(
                finding_type="amendment",
                operation=operation,
                source_doc_id=item["doc_id"],
                issue_date=item["issue_date"],
                issue_number=item.get("issue_number", ""),
                source_title=item["title"],
                target_name=previous_target_name,
                target_article=target_article,
                target_paragraph=target_paragraph,
                target_bend=target_bend,
                target_rg_date=previous_rg_date,
                target_rg_no=previous_rg_no,
                snippet=normalize_space(block)[:280],
            )
        )

    serialized_findings = [asdict(finding) for finding in findings]
    for finding in serialized_findings:
        finding["norm_fingerprint"] = build_norm_fingerprint(
            target_name=finding.get("target_name", ""),
            target_rg_no=finding.get("target_rg_no", ""),
            target_rg_date=finding.get("target_rg_date", ""),
            target_law_no=finding.get("target_law_no", ""),
        )
    return serialized_findings


def should_include_href(href: str) -> bool:
    href_low = href.lower()
    if "main.aspx?" in href_low:
        return False
    return href_low.endswith(".pdf") or href_low.endswith(".htm") or href_low.endswith(".html")


def parse_daily_listing(html: str, *, issue_date: date, base_url: str) -> list[dict[str, Any]]:
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    issue_meta = parse_issue_meta(html)
    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    for anchor in soup.select("a[href]"):
        href = (anchor.get("href") or "").strip()
        if not should_include_href(href):
            continue
        absolute_url = urljoin(base_url, href)
        if absolute_url in seen_urls:
            continue
        seen_urls.add(absolute_url)
        title = normalize_space(repair_mojibake(anchor.get_text(" ", strip=True)))
        artifact_type = classify_href(absolute_url)
        path_stem = Path(absolute_url.split("?", 1)[0]).stem
        item_category = "gunluk_sayi" if path_stem == issue_date.strftime("%Y%m%d") else "belge"
        if absolute_url.endswith(f"{issue_date:%Y%m%d}.pdf") and not title:
            title = f"{issue_meta.get('issue_label') or issue_date.isoformat()} Tarihli ve {issue_meta.get('issue_number') or ''} Sayili Resmi Gazete"
        change_kind, change_kind_label = classify_change_kind(title or path_stem, category=item_category)
        doc_id = f"resmi_gazete_{issue_date.isoformat()}_{slugify(path_stem)}"
        items.append(
            {
                "item_id": doc_id,
                "doc_id": doc_id,
                "record_type": artifact_type,
                "category": item_category,
                "category_label": "Resmi Gazete Gunluk Sayi" if item_category == "gunluk_sayi" else "Resmi Gazete Belgesi",
                "change_kind": change_kind,
                "change_kind_label": change_kind_label,
                "title": title or path_stem,
                "issue_date": issue_date.isoformat(),
                "issue_number": issue_meta.get("issue_number", ""),
                "issue_label": issue_meta.get("issue_label", ""),
                "download_url": absolute_url,
                "source_url": base_url,
                "filename": Path(absolute_url.split("?", 1)[0]).name,
            }
        )
    return items


def collect_all_items(*, start_date: date, end_date: date, limit: int = 0) -> tuple[list[dict[str, Any]], set[str], list[date]]:
    discovered: list[dict[str, Any]] = []
    discovered_ids: set[str] = set()
    failed_days: set[str] = set()
    successful_days: list[date] = []

    for issue_date in iter_dates(start_date, end_date):
        time.sleep(PAGE_DELAY)
        daily_url = build_daily_url(issue_date)
        try:
            html = fetch_text(daily_url)
            if not html:
                continue
            items = parse_daily_listing(html, issue_date=issue_date, base_url=daily_url)
            successful_days.append(issue_date)
        except Exception as exc:
            log.error("Resmi Gazete liste fetch failed: %s | %s", issue_date.isoformat(), exc)
            failed_days.add(issue_date.isoformat())
            continue

        for item in items:
            if item["doc_id"] in discovered_ids:
                continue
            discovered_ids.add(item["doc_id"])
            discovered.append(item)
            if limit and len(discovered) >= limit:
                return discovered, failed_days, successful_days

    return discovered, failed_days, successful_days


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


def enrich_item_with_change_analysis(item: dict[str, Any]) -> dict[str, Any]:
    enriched = dict(item)
    if item.get("record_type") != "html":
        enriched.setdefault("change_findings", [])
        return enriched
    try:
        html = fetch_text(item["download_url"])
    except Exception as exc:
        write_error_event({"source": "resmi_gazete", "code": "change_analysis_fetch_failed", "doc_id": item["doc_id"], "message": str(exc)})
        enriched["change_findings"] = []
        return enriched

    text = extract_plain_text_from_html(html)
    findings = analyze_document_changes(item, text)
    for finding in findings:
        finding["norm_fingerprint"] = build_norm_fingerprint(
            target_name=finding.get("target_name", ""),
            target_rg_no=finding.get("target_rg_no", ""),
            target_rg_date=finding.get("target_rg_date", ""),
            target_law_no=finding.get("target_law_no", ""),
        )
    enriched["document_text_excerpt"] = text[:1500]
    enriched["change_findings"] = findings
    if findings:
        if any(finding["finding_type"] == "repeal" for finding in findings):
            enriched["change_kind"] = "yururlukten_kaldirma"
            enriched["change_kind_label"] = "Yururlukten Kaldirma / Mulga"
        elif any("degisti" in finding["operation"] for finding in findings):
            enriched["change_kind"] = "degisiklik"
            enriched["change_kind_label"] = "Degisiklik"
    return enriched


def download_resource(item: dict[str, Any], *, artifact_stem: str, hash_registry: HashRegistry) -> dict[str, Any]:
    session = get_session()
    time.sleep(DOC_DELAY)
    response = request_with_retry(
        session,
        "GET",
        item["download_url"],
        timeout=REQUEST_TIMEOUT,
        max_retries=3,
        backoff_base=0.75,
        stream=True,
        retry_statuses={429, 500, 502, 503, 504},
    )
    response.raise_for_status()
    content = response.content
    extension = detect_download_extension(content, response.headers.get("Content-Type", ""), item["download_url"])
    if not extension:
        extension = Path(item.get("filename") or "").suffix.lower() or ".bin"
    final_path = OUT_DIR / f"{artifact_stem}{extension}"
    temp_path = final_path.with_suffix(final_path.suffix + ".download")
    atomic_write_bytes(temp_path, content)
    result = hash_registry.check_and_register(
        temp_path,
        item["doc_id"],
        "resmi_gazete",
        path_hint=str(final_path),
        etag=response.headers.get("ETag"),
        last_modified=response.headers.get("Last-Modified"),
    )
    if result["status"] == "duplicate":
        temp_path.unlink(missing_ok=True)
        return {
            "status": "duplicate",
            "bytes_written": 0,
            "saved_path": str(final_path),
            "saved_extension": extension,
            "duplicate_of_item_id": result.get("existing_item_id", ""),
            "duplicate_of_path": result.get("existing_path", ""),
        }
    temp_path.replace(final_path)
    return {
        "status": "downloaded",
        "bytes_written": final_path.stat().st_size,
        "saved_path": str(final_path),
        "saved_extension": extension,
    }


def process_item(
    item: dict[str, Any],
    *,
    checkpoint: Checkpoint,
    hash_registry: HashRegistry,
    dry_run: bool,
) -> dict[str, Any]:
    item = enrich_item_with_change_analysis(item)
    doc_id = item["doc_id"]
    artifact_stem = f"{item['issue_date']}__{item['category']}__{slugify(Path(item['filename']).stem or item['title'])}"
    meta_path = metadata_json_path(OUT_DIR, doc_id)
    meta_payload = load_meta_payload(meta_path)
    existing_artifact = find_existing_artifact(artifact_stem)
    previous_status = str(meta_payload.get("artifact_status") or ("dry_run" if meta_payload.get("dry_run") else ""))

    if checkpoint.is_done(doc_id) and meta_path.exists() and (dry_run or existing_artifact is not None or previous_status == "duplicate"):
        return {"status": "skip", "had_artifact": existing_artifact is not None, "item": item, "bytes_written": 0}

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
        return {"status": "skip", "had_artifact": True, "item": item, "bytes_written": 0}

    if dry_run:
        guessed_extension = Path(item.get("filename") or "").suffix.lower() or (".pdf" if item["record_type"] == "pdf" else ".htm")
        payload = dict(item)
        payload.update(
            {
                "saved_path": str(OUT_DIR / f"{artifact_stem}{guessed_extension}"),
                "saved_at": datetime.now().isoformat(),
                "dry_run": True,
            }
        )
        atomic_write_json(meta_path, payload)
        checkpoint.mark(doc_id, had_artifact=False)
        return {"status": "dry_run", "had_artifact": False, "item": item, "bytes_written": 0}

    artifact_result = download_resource(item, artifact_stem=artifact_stem, hash_registry=hash_registry)
    artifact_status = str(artifact_result["status"])
    payload = dict(item)
    payload.update(
        {
            "saved_path": artifact_result.get("saved_path", ""),
            "saved_at": datetime.now().isoformat(),
            "artifact_status": artifact_status,
            "saved_extension": artifact_result.get("saved_extension", ""),
        }
    )
    if artifact_status == "duplicate":
        payload["duplicate_of_item_id"] = artifact_result.get("duplicate_of_item_id", "")
        payload["duplicate_of_path"] = artifact_result.get("duplicate_of_path", "")
    atomic_write_json(meta_path, payload)
    checkpoint.mark(doc_id, had_artifact=artifact_status == "downloaded")
    return {"status": artifact_status, "had_artifact": artifact_status == "downloaded", "item": item, "bytes_written": int(artifact_result.get("bytes_written", 0))}


def build_coverage(*, day_to_items: dict[str, list[dict[str, Any]]], results: list[dict[str, Any]], failed_days: set[str]) -> list[CoverageEntry]:
    result_by_item_id = {result["item"]["doc_id"]: result for result in results if result.get("item")}
    entries: list[CoverageEntry] = []
    for day_key in sorted(set(day_to_items) | failed_days):
        items = day_to_items.get(day_key, [])
        page_results = [result_by_item_id[item["doc_id"]] for item in items if item["doc_id"] in result_by_item_id]
        entries.append(
            CoverageEntry(
                source_key=f"resmi_gazete:{day_key}",
                source_label=f"Resmi Gazete {day_key}",
                expected_count=len(items),
                parsed_count=len(items),
                ok=sum(1 for result in page_results if result["status"] == "downloaded"),
                skip=sum(1 for result in page_results if result["status"] in {"skip", "dry_run"}),
                duplicate=sum(1 for result in page_results if result["status"] == "duplicate"),
                fail=sum(1 for result in page_results if result["status"] == "error"),
                has_failures=day_key in failed_days or any(result["status"] == "error" for result in page_results),
                extra={"issue_date": day_key, "document_count": len(items)},
            )
        )
    return entries


def is_full_scope_run(args: argparse.Namespace) -> bool:
    return not any([args.limit, args.dry_run, args.start_date, args.end_date, args.days_back])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Resmi Gazete arsiv gunluk issue ve belge indirici")
    parser.add_argument("--limit", type=int, default=0, help="Sadece ilk N kaydi isle")
    parser.add_argument("--workers", type=int, default=MAX_WORKERS, help="Paralel is parcacigi sayisi")
    parser.add_argument("--dry-run", action="store_true", help="Artifact indirmeden sadece metadata yaz")
    parser.add_argument("--reset", action="store_true", help="Checkpoint ve registry state'ini sifirla")
    parser.add_argument("--start-date", default="", help="Baslangic tarihi YYYY-MM-DD")
    parser.add_argument("--end-date", default="", help="Bitis tarihi YYYY-MM-DD")
    parser.add_argument("--days-back", type=int, default=0, help="Bugunden geriye N gun tara")
    return parser.parse_known_args()[0]


def resolve_date_range(args: argparse.Namespace) -> tuple[date, date]:
    today = datetime.now().date()
    if args.start_date:
        start_date = datetime.strptime(args.start_date, "%Y-%m-%d").date()
    else:
        start_date = today - timedelta(days=max(args.days_back, 0))
    if args.end_date:
        end_date = datetime.strptime(args.end_date, "%Y-%m-%d").date()
    else:
        end_date = today
    if end_date < start_date:
        raise ValueError("end_date must be >= start_date")
    return start_date, end_date


def main() -> None:
    run_started_at = datetime.now()
    args = parse_args()
    start_date, end_date = resolve_date_range(args)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINT_FILE.parent.mkdir(parents=True, exist_ok=True)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl")
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl")

    checkpoint = Checkpoint(CHECKPOINT_FILE, save_every=50)
    hash_registry = HashRegistry(HASH_REGISTRY_FILE, save_every=50)
    coverage_report = CoverageReport(COVERAGE_REPORT_FILE, label="days")
    manifest_state = Manifest(MANIFEST_STATE_FILE, source="resmi_gazete", unit_key="resmi_gazete", unit_label="Resmi Gazete Arsivi")
    removed_registry = RemovedRegistry(REMOVED_DOCS_FILE)

    if args.reset:
        checkpoint.reset()
        hash_registry.reset()
        if MANIFEST_STATE_FILE.exists():
            MANIFEST_STATE_FILE.unlink()

    terminal.info("listeleme basladi", start_date=start_date.isoformat(), end_date=end_date.isoformat(), workers=args.workers, dry_run=args.dry_run, limit=args.limit or None)
    try:
        discovered, failed_days, successful_days = collect_all_items(start_date=start_date, end_date=end_date, limit=args.limit)
    except Exception as exc:
        log.error("Resmi Gazete listeleme basarisiz: %s", exc)
        write_error_event({"source": "resmi_gazete", "code": "listing_failed", "message": str(exc)})
        return

    day_to_items: dict[str, list[dict[str, Any]]] = {}
    for item in discovered:
        day_to_items.setdefault(item["issue_date"], []).append(item)
    terminal.info("listeleme tamamlandi", bulunan=len(discovered), gun=len(successful_days), basarisiz=len(failed_days))

    results: list[dict[str, Any]] = []
    if args.workers <= 1:
        for index, item in enumerate(discovered, start=1):
            try:
                results.append(process_item(item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run))
            except Exception as exc:
                log.error("Resmi Gazete kaydi islenemedi: %s | %s", item["doc_id"], exc)
                write_error_event({"source": "resmi_gazete", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
            terminal.progress("belgeler", current=index, total=len(discovered), force=index == len(discovered), durum=results[-1]["status"])
    else:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(process_item, item, checkpoint=checkpoint, hash_registry=hash_registry, dry_run=args.dry_run): item for item in discovered}
            completed = 0
            for future in as_completed(futures):
                item = futures[future]
                try:
                    results.append(future.result())
                except Exception as exc:
                    log.error("Resmi Gazete kaydi islenemedi: %s | %s", item["doc_id"], exc)
                    write_error_event({"source": "resmi_gazete", "code": "item_process_failed", "doc_id": item["doc_id"], "message": str(exc)})
                    results.append({"status": "error", "had_artifact": False, "item": item, "bytes_written": 0})
                completed += 1
                terminal.progress("belgeler", current=completed, total=len(discovered), force=completed == len(discovered))

    for entry in build_coverage(day_to_items=day_to_items, results=results, failed_days=failed_days):
        coverage_report.add(entry)

    checkpoint.flush()
    hash_registry.flush()
    coverage_payload = coverage_report.save()

    downloaded_ok = sum(1 for result in results if result["status"] == "downloaded")
    skipped = sum(1 for result in results if result["status"] == "skip")
    duplicates = sum(1 for result in results if result["status"] == "duplicate")
    failed = sum(1 for result in results if result["status"] == "error")
    dry_run_count = sum(1 for result in results if result["status"] == "dry_run")
    processed_items = [result["item"] for result in results if result.get("item")]

    manifest_entries = [
        {
            "doc_id": item["doc_id"],
            "item_id": item["item_id"],
            "title": item["title"][:220],
            "category": item["category"],
            "category_label": item["category_label"],
            "change_kind": item["change_kind"],
            "change_kind_label": item["change_kind_label"],
            "issue_date": item["issue_date"],
            "issue_number": item.get("issue_number", ""),
            "filename": item["filename"],
            "download_url": item["download_url"],
            "source_url": item["source_url"],
            "path": f"metadata/meta_{item['doc_id']}.json",
        }
        for item in processed_items
    ]

    run_finished_at = datetime.now()
    full_scope_run = is_full_scope_run(args)
    if full_scope_run:
        diff = manifest_state.diff(manifest_entries)
        for entry in diff.removed:
            removed_registry.record_removed(entry["doc_id"], source="resmi_gazete", unit_key="resmi_gazete", unit_label="Resmi Gazete Arsivi", title=entry.get("title", ""))
        for entry in diff.unchanged + diff.new:
            removed_registry.record_restored(entry["doc_id"], source="resmi_gazete", unit_key="resmi_gazete", unit_label="Resmi Gazete Arsivi", title=entry.get("title", ""))
        manifest_state.save(manifest_entries, fetched_at=run_finished_at.isoformat())

    change_summary_payload = build_change_summary(processed_items)
    change_findings_payload = build_change_findings_summary(processed_items)
    change_bundles_payload = build_change_bundles_summary(processed_items)
    norm_timeline_payload = build_norm_timeline_summary(change_bundles_payload)
    norm_watchlist_payload = build_norm_watchlist_summary(norm_timeline_payload)
    write_json_artifact(OUT_DIR, "coverage_report.json", payload=coverage_payload)
    write_json_artifact(OUT_DIR, "mevzuat_degisimleri.json", payload=change_summary_payload)
    write_json_artifact(OUT_DIR, "mevzuat_degisim_detaylari.json", payload=change_findings_payload)
    write_json_artifact(OUT_DIR, "mevzuat_degisim_bundleleri.json", payload=change_bundles_payload)
    write_json_artifact(OUT_DIR, "norm_timeline.json", payload=norm_timeline_payload)
    write_json_artifact(OUT_DIR, "norm_watchlist.json", payload=norm_watchlist_payload)
    ensure_jsonl_artifact(OUT_DIR, "errors.jsonl", source_path=ERRORS_FILE)
    ensure_jsonl_artifact(OUT_DIR, "removed_docs.jsonl", source_path=REMOVED_DOCS_FILE)
    write_json_artifact(
        OUT_DIR,
        "manifest.json",
        payload=build_manifest_index(
            source="resmi_gazete",
            manifest_scope="global",
            unit_type="document",
            manifests=[{"unit_key": "resmi_gazete", "unit_label": "Resmi Gazete Arsivi", "document_count": len(manifest_entries), "documents": manifest_entries}],
            generated_at=run_finished_at.isoformat(),
        ),
    )
    write_run_summary(
        OUT_DIR,
        {
            "source": "resmi_gazete",
            "run_started_at": run_started_at.isoformat(),
            "run_finished_at": run_finished_at.isoformat(),
            "status": "partial" if (failed or failed_days) else "success",
            "duration_seconds": round((run_finished_at - run_started_at).total_seconds(), 3),
            "mode": {
                "limit": args.limit or None,
                "dry_run": args.dry_run,
                "start_date": start_date.isoformat(),
                "end_date": end_date.isoformat(),
                "days_back": args.days_back or None,
            },
            "scope": {"unit_type": "issue_date", "units_total": len(successful_days) + len(failed_days), "units_processed": len(successful_days), "units_failed": len(failed_days)},
            "documents": {
                "expected_total": len(discovered),
                "discovered_total": len(discovered),
                "downloaded_ok": downloaded_ok,
                "skipped": skipped + dry_run_count,
                "duplicates": duplicates,
                "failed": failed,
                "bytes_written": sum(int(result.get("bytes_written", 0)) for result in results),
            },
            "change_detection": change_summary_payload["counts"],
            "change_findings": {
                "finding_count": change_findings_payload["finding_count"],
                "operation_counts": change_findings_payload["operation_counts"],
            },
            "change_bundles": {
                "bundle_count": change_bundles_payload["bundle_count"],
                "operation_bundle_counts": change_bundles_payload["operation_bundle_counts"],
            },
            "norm_timeline": {
                "timeline_count": norm_timeline_payload["timeline_count"],
            },
            "norm_watchlist": {
                "watch_count": norm_watchlist_payload["watch_count"],
                "risk_counts": norm_watchlist_payload["risk_counts"],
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
                "change_summary": "mevzuat_degisimleri.json",
                "change_findings": "mevzuat_degisim_detaylari.json",
                "change_bundles": "mevzuat_degisim_bundleleri.json",
                "norm_timeline": "norm_timeline.json",
                "norm_watchlist": "norm_watchlist.json",
                "errors": "errors.jsonl",
                "removed_docs": "removed_docs.jsonl",
                "manifest_scope": "global",
                "manifest_state_updated": full_scope_run,
            },
        },
    )

    log.info("Resmi Gazete tamamlandi | kayit=%s ok=%s skip=%s dup=%s fail=%s dry_run=%s", len(discovered), downloaded_ok, skipped, duplicates, failed, dry_run_count)
    terminal.summary("calistirma tamamlandi", belgeler=len(discovered), ok=downloaded_ok, skip=skipped, duplicate=duplicates, fail=failed, dry_run=dry_run_count, sure_saniye=round((run_finished_at - run_started_at).total_seconds(), 3))


if __name__ == "__main__":
    main()
