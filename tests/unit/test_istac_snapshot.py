from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "istac"))
FIXTURES = ROOT / "tests" / "fixtures" / "istac"

import istac_hakem_kararlari_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_list_page_extracts_detail_urls():
    items = mod.parse_list_page(load_fixture("list_snapshot.html"))

    assert len(items) == 2
    assert items[0]["category"] == "hakem_karari"
    assert items[0]["download_url"] == "https://tahkim.istac.org.tr/core/hakem-kararlari/tr/87d4e7c7-7d0f-4791-a7f2-c3c441c240fd/"
    assert items[0]["decision_date_text"] == "Oca 01, 2024"
    assert items[1]["doc_id"] == "istac_89b0e5c5-3dd8-4a52-a220-293b5b269f7f"


def test_parse_detail_page_extracts_page_images():
    payload = mod.parse_detail_page(
        load_fixture("detail_snapshot.html"),
        detail_url="https://tahkim.istac.org.tr/core/hakem-kararlari/tr/89b0e5c5-3dd8-4a52-a220-293b5b269f7f/",
    )

    assert payload["title"] == "Hakem Kararı"
    assert payload["decision_date_text"] == "Oca 01, 2024"
    assert payload["page_count"] == 3
    assert payload["page_image_urls"][0] == "https://tahkim.istac.org.tr/core/hakem-kararlari/tr/89b0e5c5-3dd8-4a52-a220-293b5b269f7f/page/1/"
