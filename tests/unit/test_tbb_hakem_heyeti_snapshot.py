from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "tbb_hakem_heyeti"))
FIXTURES = ROOT / "tests" / "fixtures" / "tbb_hakem_heyeti"

import tbb_hakem_heyeti_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_yillik_raporlar_filters_navigation_pdf():
    items = mod.parse_page_items(load_fixture("yillik_raporlar_snapshot.html"), mod.SEED_SOURCES[0])

    assert len(items) == 2
    assert items[0]["category"] == "yillik_rapor"
    assert items[0]["year"] == "2024"
    assert items[0]["download_url"].endswith("/5980")


def test_parse_ilgili_duzenlemeler_extracts_teblig_pdf():
    items = mod.parse_page_items(load_fixture("ilgili_duzenlemeler_snapshot.html"), mod.SEED_SOURCES[1])

    assert len(items) == 1
    assert items[0]["category"] == "duzenleme"
    assert "Teblig" in items[0]["title"]


def test_parse_basvuru_formu_extracts_form_pdf():
    items = mod.parse_page_items(load_fixture("basvuru_formu_snapshot.html"), mod.SEED_SOURCES[2])

    assert len(items) == 1
    assert items[0]["category"] == "basvuru_formu"
    assert items[0]["download_url"].endswith("/734")


def test_parse_bilgi_brosuru_extracts_brochure_pdf():
    items = mod.parse_page_items(load_fixture("bilgi_brosuru_snapshot.html"), mod.SEED_SOURCES[3])

    assert len(items) == 1
    assert items[0]["category"] == "bilgi_brosuru"
    assert items[0]["download_url"].endswith("/735")


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert mod.is_full_scope_run(args) is False
