from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sources.tff_tahkim.tff_tahkim_kararlari_downloader import parse_detail_page, parse_list_page


FIXTURES = ROOT / "tests" / "fixtures" / "tff_tahkim"


def test_parse_list_page_discovers_tff_tahkim_items():
    html = (FIXTURES / "list_snapshot.html").read_text(encoding="utf-8")

    items = parse_list_page(html)

    assert [item["ftxt_id"] for item in items] == ["50196", "50172", "50015"]
    assert items[0]["title"] == "Tahkim Kurulu Kararlari - 07.04.2026"
    assert items[0]["decision_date"] == "2026-04-07"
    assert items[0]["download_url"] == "https://www.tff.org/default.aspx?pageID=247&ftxtID=50196"


def test_parse_detail_page_extracts_title_date_and_body():
    html = (FIXTURES / "detail_snapshot.html").read_text(encoding="utf-8")

    payload = parse_detail_page(html, detail_url="https://www.tff.org/default.aspx?pageID=247&ftxtID=50015")

    assert payload["title"] == "Tahkim Kurulu Karari - 22.03.2026"
    assert payload["decision_date"] == "2026-03-22"
    assert "E.2026/141 - K.2026/526" in payload["body_text"]
    assert payload["body_length"] > 50
