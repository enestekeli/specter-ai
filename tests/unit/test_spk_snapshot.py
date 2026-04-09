from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "spk"))

import spk_bulten_downloader as spk_mod


YEAR_HTML = """
<html><body>
  <a href="/data/abcdef123456/2024-60.pdf">Bulten No : 2024/60 - Yayimlanma : 31 Aralik 2024 Sali</a>
  <a href="/data/abcdef123456/2024-59.pdf">2024-59</a>
  <a href="/spk-bultenleri/gecmis-yillara-ait-bultenler/2023-yili-spk-bultenleri">2023</a>
  <a href="?s=2">&gt;</a>
</body></html>
"""


def test_parse_bulten_no_supports_multiple_formats():
    assert spk_mod.parse_bulten_no("Bulten No : 2024/60") == ("2024", "60")
    assert spk_mod.parse_bulten_no("2024-54") == ("2024", "54")


def test_parse_yayin_tarihi_maps_tr_months():
    assert spk_mod.parse_yayin_tarihi("Yayimlanma : 31 Aralik 2024 Sali") == "2024-12-31"


def test_parse_year_page_extracts_pdf_items():
    items = spk_mod.parse_year_page(YEAR_HTML, year_slug="2024-yili-spk-bultenleri")

    assert len(items) == 2
    assert items[0]["doc_id"] == "spk_2024_060"
    assert items[0]["pdf_url"] == "https://www.spk.gov.tr/data/abcdef123456/2024-60.pdf"
    assert items[1]["bulten_no_norm"] == "2024-059"


def test_has_next_page_detects_pagination_link():
    assert spk_mod._has_next_page(YEAR_HTML) is True


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=5, dry_run=False, year="")

    assert spk_mod.is_full_scope_run(args) is False
