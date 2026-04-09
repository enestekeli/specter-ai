from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "masak"))
FIXTURES = ROOT / "tests" / "fixtures" / "masak"

import masak_duyuru_downloader as masak_mod


CONTENT_HTML = (FIXTURES / "content_snapshot.html").read_text(encoding="utf-8")
REFRESH_HTML = (FIXTURES / "refresh_snapshot.html").read_text(encoding="utf-8")


def test_extract_links_from_content_returns_absolute_links():
    links = masak_mod.extract_links_from_content(CONTENT_HTML)

    assert links == ["https://ms.hmb.gov.tr/uploads/sites/12/2025/09/ornek-rehber.pdf"]


def test_extract_refresh_target_reads_meta_redirect():
    assert masak_mod.extract_refresh_target(REFRESH_HTML) == "https://masak.hmb.gov.tr/rehberler"


def test_parse_post_record_extracts_downloadable_link():
    parsed = masak_mod.parse_post_record(
        {
            "id": 5576,
            "date": "2025-09-10T10:00:00",
            "modified": "2025-09-11T10:00:00",
            "slug": "supheli-islem-bildirim-rehberleri-guncellenmistir",
            "title": {"rendered": "Supheli Islem Bildirim Rehberleri Guncellenmistir"},
            "excerpt": {"rendered": "<p>Ozet</p>"},
            "content": {"rendered": CONTENT_HTML},
            "categories": [27],
            "presentation_file": None,
        }
    )

    assert parsed["doc_id"] == "masak_post_5576"
    assert parsed["download_url"].endswith("ornek-rehber.pdf")
    assert parsed["category_labels"] == ["yukumluluklere_uyum"]


def test_parse_post_record_keeps_refresh_target_when_no_file():
    parsed = masak_mod.parse_post_record(
        {
            "id": 5896,
            "date": "2025-10-01T10:00:00",
            "modified": "2025-10-01T10:00:00",
            "slug": "kisyf-rehberi",
            "title": {"rendered": "KISYF Rehberi"},
            "excerpt": {"rendered": "<p>Ozet</p>"},
            "content": {"rendered": REFRESH_HTML},
            "categories": [9],
            "presentation_file": None,
        }
    )

    assert parsed["download_url"] == ""
    assert parsed["refresh_target"] == "https://masak.hmb.gov.tr/rehberler"


def test_should_include_page_detects_reference_pages():
    assert masak_mod.should_include_page(
        {
            "slug": "rehberler",
            "title": {"rendered": "Rehberler"},
            "content": {"rendered": "<p>PDF rehberler</p>"},
            "page_sidebar": "",
        }
    ) is True


def test_parse_page_record_extracts_single_download():
    parsed = masak_mod.parse_page_record(
        {
            "id": 147,
            "date": "2025-10-01T10:00:00",
            "modified": "2025-10-02T10:00:00",
            "slug": "rehberler",
            "title": {"rendered": "Rehberler"},
            "excerpt": {"rendered": "<p>Ozet</p>"},
            "content": {"rendered": '<p><a href="https://ms.hmb.gov.tr/uploads/sites/12/2025/10/rehber.pdf">Rehber PDF</a></p>'},
            "page_sidebar": "",
        }
    )

    assert parsed["doc_id"] == "masak_page_147"
    assert parsed["record_type"] == "page"
    assert parsed["download_url"].endswith("rehber.pdf")


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=5, dry_run=False, category_id=0)

    assert masak_mod.is_full_scope_run(args) is False
