from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "epdk"))

import epdk_kurul_kararlari_downloader as epdk_mod


ACCORDION_HTML = """
<html><body>
  <a data-id="33883" onclick="ShowDetailList(this);">Lisans</a>
  <a data-id="33884" onclick="ShowDetailList(this);">Tarife</a>
</body></html>
"""


def test_parse_accordion_items_extracts_fids():
    items = epdk_mod.parse_accordion_items(ACCORDION_HTML)

    assert items == [
        {"fId": "33883", "label": "Lisans"},
        {"fId": "33884", "label": "Tarife"},
    ]


def test_parse_karar_prefers_pdf_file():
    parsed = epdk_mod.parse_karar(
        {
            "IsLink": 1,
            "Number": "12799-9",
            "Title": "Ornek Kurul Karari",
            "Date": "08.08.2024",
            "RgDate": "10.08.2024",
            "RgNumber": "32628",
            "MulgaTitle": "",
            "FastAccessDetail": [
                {"IsFileType": 2, "ContentId": 111, "ContentType": 11, "Title": "Word"},
                {"IsFileType": 2, "ContentId": 222, "ContentType": 8, "Title": "PDF"},
            ],
        },
        piyasa_key="elektrik",
        piyasa_label="Elektrik Piyasasi",
        fid="33883",
        fid_label="Lisans",
    )

    assert parsed is not None
    assert parsed["doc_id"] == "epdk_elektrik_12799_9"
    assert parsed["date"] == "2024-08-08"
    assert parsed["pdf_content_id"] == 222
    assert parsed["pdf_url"].endswith("id=222")


def test_parse_karar_marks_external_link_without_download():
    parsed = epdk_mod.parse_karar(
        {
            "IsLink": 2,
            "Number": "5307/2024",
            "Title": "Harici Duyuru",
            "Date": "01.01.2024",
            "Url": "https://example.org/doc",
            "FastAccessDetail": [],
        },
        piyasa_key="petrol",
        piyasa_label="Petrol Piyasasi",
        fid="1",
        fid_label="Diger",
    )

    assert parsed is not None
    assert parsed["pdf_url"] == ""
    assert parsed["external_url"] == "https://example.org/doc"


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=0, dry_run=False, piyasa="elektrik")

    assert epdk_mod.is_full_scope_run(args) is False
