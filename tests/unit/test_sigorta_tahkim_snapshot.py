from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "sigorta_tahkim"))
FIXTURES = ROOT / "tests" / "fixtures" / "sigorta_tahkim"

import sigorta_tahkim_kararlari_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_hakem_karar_dergisi_page_extracts_multiple_pdfs():
    items = mod.parse_page_items(load_fixture("hakem_karar_dergisi_snapshot.html"), mod.SEED_SOURCES[0])

    assert len(items) == 2
    assert items[0]["category"] == "hakem_karar_dergisi"
    assert items[0]["year"] == "2025"
    assert items[0]["issue_number"] == "64"
    assert items[0]["download_url"].endswith("karardrgs64.pdf")


def test_parse_bulten_page_extracts_single_pdf():
    items = mod.parse_page_items(load_fixture("bulten_snapshot.html"), mod.SEED_SOURCES[1])

    assert len(items) == 1
    assert items[0]["category"] == "bulten"
    assert items[0]["year"] == "2025"
    assert items[0]["issue_number"] == "64"


def test_parse_faaliyet_page_extracts_yearly_reports():
    items = mod.parse_page_items(load_fixture("faaliyet_raporu_snapshot.html"), mod.SEED_SOURCES[2])

    assert len(items) == 2
    assert items[0]["category"] == "faaliyet_raporu"
    assert items[0]["year"] == "2025"
    assert items[1]["year"] == "2024"


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert mod.is_full_scope_run(args) is False
