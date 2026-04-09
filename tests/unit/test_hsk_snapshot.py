from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "hsk"))
FIXTURES = ROOT / "tests" / "fixtures" / "hsk"

import hsk_kararlari_downloader as hsk_mod


SEED_HTML = (FIXTURES / "seed_page_snapshot.html").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "detail_page_snapshot.html").read_text(encoding="utf-8")


def test_parse_seed_page_extracts_documents_and_detail_pages():
    items = hsk_mod.parse_seed_page(
        SEED_HTML,
        page_url="https://www.hsk.gov.tr/ilke-kararlari",
        category_key="ilke_kararlari",
        category_label="Ilke Kararlari",
    )

    assert len(items) == 2
    assert items[0]["download_url"].endswith("derece-ilke-kararipdf.pdf")
    assert items[1]["detail_url"].endswith("/birinci-sinifa-ayrilma-esaslarina-iliskin-ilke-karari")


def test_parse_detail_page_extracts_first_download():
    parsed = hsk_mod.parse_detail_page(DETAIL_HTML, detail_url="https://www.hsk.gov.tr/birinci-sinifa-ayrilma")

    assert parsed["title"] == "Birinci Sinifa Ayrilma Esaslarina Iliskin Ilke Karari"
    assert parsed["download_url"].endswith("birinci-sinifa-ayrilma-esaslarina-iliskin-ilke-kararipdf.pdf")


def test_looks_like_decision_title_filters_navigation():
    assert hsk_mod.looks_like_decision_title("Karar-1") is True
    assert hsk_mod.looks_like_decision_title("Istisare Kararlari") is False


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert hsk_mod.is_full_scope_run(args) is False
