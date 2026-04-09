from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "ombudsman"))

import ombudsman_kararlari_downloader as ombudsman_mod


def test_build_dt_payload_sets_datatables_defaults():
    payload = ombudsman_mod.build_dt_payload(50, 50, basnoyil="2026")

    assert payload["draw"] == "2"
    assert payload["start"] == "50"
    assert payload["length"] == "50"
    assert payload["basnoyil"] == "2026"
    assert payload["columns[0][data]"] == "sikayeT_NO"


def test_build_pdf_url_encodes_path_and_date():
    url = ombudsman_mod.build_pdf_url(
        r"20260209\293814\Yayin\Karar-2026-4092.pdf",
        "2026-03-04T18:07:37.807449",
    )

    assert "Arama/Download?url=" in url
    assert "Karar-2026-4092.pdf" in url
    assert "2026-03-04T18%3A07%3A37.807449" in url


def test_parse_record_normalizes_core_fields():
    parsed = ombudsman_mod.parse_record(
        {
            "id": 1,
            "sikayeT_NO": "2026/4092",
            "karaR_NO": "2026/77",
            "karaR_TARIH": "2026-03-04T18:07:37.807449",
            "karaR_YAYIN_URL": r"20260209\293814\Yayin\Karar-2026-4092.pdf",
            "karaR_TURU": "Tavsiye Karari",
            "evraK_KONU": "Imar planina iliskin sikayet",
            "sikayeT_EDILEN_KURUM": "Ornek Belediye",
            "sikayeT_KONU": "Imar",
            "sikayeT_ALT_KONU": "Ruhsat",
            "sikayeT_TARIH": "2026-02-09T10:00:00",
            "evraK_ID": 293814,
        }
    )

    assert parsed["doc_id"] == "ombudsman_2026_04092"
    assert parsed["yil"] == "2026"
    assert parsed["karar_tarih"] == "2026-03-04"
    assert parsed["pdf_url"].startswith("https://kararlar.ombudsman.gov.tr/Arama/Download?")
    assert parsed["title"].startswith("Ombudsman Karar")


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=10, dry_run=False, year="")

    assert ombudsman_mod.is_full_scope_run(args) is False
