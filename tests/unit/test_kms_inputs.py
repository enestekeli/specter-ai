from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "kms"))

import mevzuat_downloader as kms_mod


def test_load_kurumlar_uses_existing_file(tmp_path: Path):
    kurumlar_file = tmp_path / "kurumlar_mevzuatli.json"
    payload = [{"kaysis_id": "1", "name": "Ornek Kurum", "mevzuat_count": 2}]
    kurumlar_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    assert kms_mod.load_kurumlar(kurumlar_file) == payload


def test_build_kurumlar_from_detsis_filters_mevzuatli_only(tmp_path: Path):
    master_path = tmp_path / "detsis_master_kurumlar.json"
    status_path = tmp_path / "detsis_mevzuat_durumu.json"
    master_path.write_text(
        json.dumps(
            {
                "1001": {"birimAdi": "Adalet Bakanligi"},
                "2002": {"birimAdi": "Pasif Kurum"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    status_path.write_text(
        json.dumps(
            {
                "1001": {"mevzuat_var": True, "mevzuat_row_count": 4},
                "2002": {"mevzuat_var": False, "mevzuat_row_count": 0},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    payload = kms_mod.build_kurumlar_from_detsis(master_path, status_path)

    assert payload == [
        {
            "kaysis_id": "1001",
            "name": "Adalet Bakanligi",
            "mevzuat_count": 4,
            "source": "detsis_fallback",
        }
    ]
