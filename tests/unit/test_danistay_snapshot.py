from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sources.danistay.danistay_kararlari_downloader import parse_document_page, parse_results_payload, parse_search_page


FIXTURES = ROOT / "tests" / "fixtures" / "danistay"


def test_parse_search_page_extracts_reported_total_and_chambers():
    html = (FIXTURES / "search_page_snapshot.html").read_text(encoding="utf-8")

    payload = parse_search_page(html)

    assert payload["reported_total"] == 383173
    assert payload["captcha_enabled"] is False
    assert payload["chambers"] == ["İdare Dava Daireleri Kurulu", "1. Daire", "13. Daire", "17. Daire"]


def test_parse_results_payload_extracts_rows():
    payload = json.loads((FIXTURES / "results_payload_sample.json").read_text(encoding="utf-8"))

    items, total = parse_results_payload(payload, chamber="13. Daire")

    assert total == 27162
    assert len(items) == 2
    assert items[0]["decision_id"] == "1182843900"
    assert items[0]["karar_tarihi_iso"] == "2025-10-21"
    assert items[0]["record_type"] == "json"


def test_parse_document_page_extracts_text_and_fields():
    html = (FIXTURES / "detail_page_snapshot.html").read_text(encoding="utf-8")

    payload = parse_document_page(html)

    assert payload["title_line"].startswith("13. Daire 2025/2433 E.")
    assert payload["parsed_esas_no"] == "2025/2433"
    assert payload["parsed_karar_no"] == "2025/3219"
    assert "Dava konusu işlemin iptaline karar verilmiştir." in payload["document_text"]
