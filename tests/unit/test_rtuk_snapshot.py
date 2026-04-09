from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "rtuk"))
FIXTURES = ROOT / "tests" / "fixtures" / "rtuk"

import rtuk_kararlari_downloader as rtuk_mod


ILKE_LIST_HTML = (FIXTURES / "ilke_list_page_snapshot.html").read_text(encoding="utf-8")
ARCHIVE_HTML = (FIXTURES / "archive_page_snapshot.html").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "detail_page_snapshot.html").read_text(encoding="utf-8")
DETAIL_WITH_PDF_HTML = (FIXTURES / "detail_page_with_pdf_snapshot.html").read_text(encoding="utf-8")


def test_parse_ilke_list_page_extracts_items():
    items = rtuk_mod.parse_ilke_list_page(
        ILKE_LIST_HTML,
        page_url="https://www.rtuk.gov.tr/ust-kurul-ilke-kararlari-36",
    )

    assert len(items) == 2
    assert items[0]["detail_url"].endswith("/4663")
    assert items[0]["category"] == "ilke_kararlari"


def test_parse_archive_list_page_extracts_pdfs():
    items = rtuk_mod.parse_archive_list_page(
        ARCHIVE_HTML,
        page_url="https://www.rtuk.gov.tr/ust-kurul-kararlari-arsivi/4630",
    )

    assert len(items) == 2
    assert items[0]["download_url"].endswith("2008_kararlar.pdf")
    assert items[0]["year"] == "2008"


def test_parse_ilke_detail_page_extracts_content():
    parsed = rtuk_mod.parse_ilke_detail_page(
        DETAIL_HTML,
        detail_url="https://www.rtuk.gov.tr/spor-programlari-hakkinda-ust-kurul-ilke-karari/4663",
    )

    assert parsed["title"] == "Spor Programlari Hakkinda Ust Kurul Ilke Karari"
    assert "19/12/2023" in parsed["content_text"]
    assert parsed["download_url"] == ""


def test_parse_ilke_detail_page_extracts_single_pdf_link():
    parsed = rtuk_mod.parse_ilke_detail_page(
        DETAIL_WITH_PDF_HTML,
        detail_url="https://www.rtuk.gov.tr/medyada-siddetle-mucadele-etik-ilkeleri/5050",
    )

    assert parsed["title"] == "Medyada Siddetle Mucadele Etik Ilkeleri"
    assert parsed["download_url"] == "https://www.rtuk.gov.tr/Media/FM/Birimler/kararlar/etik-ilkeler.pdf"
    assert parsed["links"] == ["https://www.rtuk.gov.tr/Media/FM/Birimler/kararlar/etik-ilkeler.pdf"]


def test_build_html_artifact_includes_links_and_content():
    html_bytes = rtuk_mod.build_html_artifact(
        {
            "title": "Ornek RTUK Karari",
            "category_label": "Ust Kurul Ilke Kararlari",
            "source_url": "https://www.rtuk.gov.tr/ornek",
            "content_html": "<article><p>Govde metni</p></article>",
            "links": ["https://www.rtuk.gov.tr/doc.pdf"],
        }
    )

    html = html_bytes.decode("utf-8")
    assert "Ornek RTUK Karari" in html
    assert "Govde metni" in html
    assert "https://www.rtuk.gov.tr/doc.pdf" in html


def test_collect_all_items_respects_category_filter(monkeypatch):
    def fake_fetch_html(url: str) -> str:
        if "ilke-kararlari" in url:
            return ILKE_LIST_HTML
        if "arsivi" in url:
            return ARCHIVE_HTML
        raise AssertionError(f"unexpected url: {url}")

    monkeypatch.setattr(rtuk_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(rtuk_mod, "PAGE_DELAY", 0.0)

    items, failed = rtuk_mod.collect_all_items(category_filter="arsiv_pdf")

    assert failed == set()
    assert len(items) == 2
    assert all(item["category"] == "arsiv_pdf" for item in items)


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert rtuk_mod.is_full_scope_run(args) is False
