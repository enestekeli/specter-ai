from __future__ import annotations

import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sources.danistay.danistay_downloader import (
    extract_rows,
    normalize_space,
    parse_document,
    parse_list_response,
)

FIXTURES = ROOT / "tests" / "fixtures" / "danistay"


def test_parse_search_page_extracts_chambers():
    html = (FIXTURES / "search_page_snapshot.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    chambers = [normalize_space(opt.get("value", "")) for opt in soup.select("#daire option") if normalize_space(opt.get("value", ""))]
    assert "1. Daire" in chambers
    assert "13. Daire" in chambers
    assert "17. Daire" in chambers
    assert len(chambers) >= 4


def test_parse_results_payload_extracts_rows():
    raw_text = (FIXTURES / "results_payload_sample.json").read_text(encoding="utf-8")
    payload = parse_list_response(raw_text)
    items, total = extract_rows(payload)

    assert total > 0
    assert len(items) >= 1
    assert items[0].get("id")
    assert items[0].get("esasNo")


def test_parse_document_page_extracts_text_and_fields():
    html = (FIXTURES / "detail_page_snapshot.html").read_text(encoding="utf-8")

    payload = parse_document(html)

    assert payload["title_line"].startswith("13. Daire 2025/2433 E.")
    assert payload["parsed_esas_no"] == "2025/2433"
    assert payload["parsed_karar_no"] == "2025/3219"
    assert "Dava konusu işlemin iptaline karar verilmiştir." in payload["document_text"]
