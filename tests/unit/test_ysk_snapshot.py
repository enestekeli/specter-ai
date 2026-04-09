from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "ysk"))
FIXTURES = ROOT / "tests" / "fixtures" / "ysk"

import ysk_kararlari_downloader as ysk_mod


KARAR_SAMPLE = json.loads((FIXTURES / "kararlar_sample.json").read_text(encoding="utf-8"))[0]
ILKE_SAMPLE = json.loads((FIXTURES / "ilke_kararlari_sample.json").read_text(encoding="utf-8"))[0]


def test_parse_karar_record_builds_pdf_url():
    parsed = ysk_mod.parse_karar_record(KARAR_SAMPLE)

    assert parsed["doc_id"] == "ysk_karar_2026_160_pdf"
    assert parsed["karar_tarihi"] == "2026-03-25"
    assert parsed["download_url"] == "https://www.ysk.gov.tr/doc/karar/dosya/58015448/2026-160.pdf"


def test_parse_ilke_record_builds_html_url():
    parsed = ysk_mod.parse_ilke_record(ILKE_SAMPLE)

    assert parsed["doc_id"] == "ysk_ilke_317_htm"
    assert parsed["karar_tarihi"] == "2008-12-05"
    assert parsed["download_url"] == "https://www.ysk.gov.tr/doc/ilkeKarar/dosya/3149/317.htm"
    assert "KAMU KURUMU" in parsed["title"]


def test_build_download_url_uses_category_template():
    assert ysk_mod.build_download_url("karar", cmdocid=10, filename="a.pdf") == "https://www.ysk.gov.tr/doc/karar/dosya/10/a.pdf"
    assert ysk_mod.build_download_url("ilke_karari", cmdocid=20, filename="b.htm") == "https://www.ysk.gov.tr/doc/ilkeKarar/dosya/20/b.htm"


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert ysk_mod.is_full_scope_run(args) is False
