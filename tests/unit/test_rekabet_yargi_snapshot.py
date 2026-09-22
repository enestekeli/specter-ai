from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "rekabet"))
FIXTURES = ROOT / "tests" / "fixtures" / "rekabet_yargi"

import rekabet_yargi_kararlari_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_dava_list_page_extracts_records():
    items = mod.parse_dava_list_page(load_fixture("dava_list_snapshot.html"))

    assert items == [
        {
            "item_id": "rekabet_dava_071071d2-9efd-44c7-a3d4-a5b95b66ae3e",
            "doc_id": "rekabet_dava_071071d2-9efd-44c7-a3d4-a5b95b66ae3e",
            "category": "dava",
            "category_label": "Rekabet Dava Arama",
            "record_type": "json",
            "title": "Migros Ticaret A.Ş.",
            "davaci": "Migros Ticaret A.Ş.",
            "dava_esas_no": "2022/1534",
            "mahkeme": "Ankara 23. İdare Mahkemesi",
            "dava_id": "071071d2-9efd-44c7-a3d4-a5b95b66ae3e",
            "detail_url": "https://www.rekabet.gov.tr/DavaDetay?davaId=071071d2-9efd-44c7-a3d4-a5b95b66ae3e",
            "source_url": "https://www.rekabet.gov.tr/tr/Davalar",
        }
    ]


def test_parse_safahat_list_page_extracts_records():
    items = mod.parse_safahat_list_page(load_fixture("safahat_list_snapshot.html"))

    assert items == [
        {
            "item_id": "rekabet_safahat_b1bae55d-21b0-41fe-ba9e-d30fa8fb9205",
            "doc_id": "rekabet_safahat_b1bae55d-21b0-41fe-ba9e-d30fa8fb9205",
            "category": "safahat",
            "category_label": "Rekabet Mahkeme Karari Arama",
            "record_type": "pdf",
            "title": "Facebook Inc. Facebook Ireland Limited",
            "safahat_esas_no": "2022/277",
            "yayinlanma_tarihi": "20.1.2023",
            "yayinlanma_tarihi_iso": "2023-01-20",
            "safahat_karar_no": "2022/1557",
            "karar_tarihi": "21.12.2022",
            "karar_tarihi_iso": "2022-12-21",
            "safahat_id": "b1bae55d-21b0-41fe-ba9e-d30fa8fb9205",
            "download_url": "https://www.rekabet.gov.tr/Safahat?safahatId=b1bae55d-21b0-41fe-ba9e-d30fa8fb9205",
            "dava_detail_url": "https://www.rekabet.gov.tr/tr/DavaDetay?davaId=e48ad6c6-c642-409d-9aad-46dcf2a36295",
            "source_url": "https://www.rekabet.gov.tr/tr/Safahatlar",
        }
    ]


def test_parse_dava_detail_page_extracts_board_decision_and_stages():
    parsed = mod.parse_dava_detail_page(
        load_fixture("dava_detail_snapshot.html"),
        detail_url="https://www.rekabet.gov.tr/tr/DavaDetay?davaId=071071d2-9efd-44c7-a3d4-a5b95b66ae3e",
    )

    assert parsed["board_decision"]["kurul_karar_no"] == "22-26/416-173"
    assert parsed["board_decision"]["kurul_karar_tarihi_iso"] == "2022-06-09"
    assert parsed["stage_count"] == 2
    assert parsed["stages"][1]["karar_tipi"] == "YD İtiraz Red Kararı"
    assert parsed["stages"][1]["safahat_esas_no"] == "2022/758"


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert mod.is_full_scope_run(args) is False
