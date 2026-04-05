"""
Unit tests for KAYSIS discovery reconciliation.
Calistir: pytest tests/unit/test_kaysis_discovery_reconciliation.py -v
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
MODULE_PATHS = [
    ROOT / "tools" / "kaysis_kurum_scraper.py",
]


def load_module(module_path: Path):
    import sys
    parent = str(module_path.parent)
    inserted = parent not in sys.path
    if inserted:
        sys.path.insert(0, parent)
    # Önceki testlerin enjekte ettiği stub'ı geçici olarak kaldır;
    # modül gerçek kaysis_common'ı import etsin.
    prev_kaysis_common = sys.modules.pop("kaysis_common", None)
    try:
        spec = importlib.util.spec_from_file_location(module_path.stem + "_" + module_path.parent.name, module_path)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module
    finally:
        if inserted:
            sys.path.remove(parent)
        # Stub varsa geri koy, yoksa bırak (gerçek modül sys.modules'da kalır)
        if prev_kaysis_common is not None:
            sys.modules["kaysis_common"] = prev_kaysis_common


@pytest.mark.parametrize("module_path", MODULE_PATHS)
def test_reconcile_discovery_coverage_reports_exact_and_fuzzy_matches(module_path, tmp_path, monkeypatch):
    module = load_module(module_path)

    master_entries = [
        {
            "name": "Adalet Bakanlığı",
            "official_site": "https://adalet.gov.tr",
            "edevlet_link": "https://turkiye.gov.tr/adalet-bakanligi",
            "category": "Kamu Kurumları",
        },
        {
            "name": "Bozok Üniversitesi",
            "official_site": "https://bozok.edu.tr",
            "edevlet_link": "https://turkiye.gov.tr/yozgat-bozok-universitesi",
            "category": "Kamu Kurumları",
        },
        {
            "name": "Danıştay Başkanlığı",
            "official_site": "https://danistay.gov.tr",
            "edevlet_link": "https://turkiye.gov.tr/danistay-baskanligi",
            "category": "Kamu Kurumları",
        },
    ]

    monkeypatch.setattr(module, "load_master_kurumlar", lambda: master_entries)
    monkeypatch.setattr(module, "RECONCILIATION_FILE", str(tmp_path / "reconciliation.json"))

    report = module.reconcile_discovery_coverage({
        24301050: "ADALET BAKANLIĞI",
        24309999: "YOZGAT BOZOK ÜNİVERSİTESİ",
        24308888: "UYDURMA KURUM BAŞKANLIĞI",
    })

    assert report["summary"]["master_count"] == 3
    assert report["summary"]["kaysis_count"] == 3
    assert report["summary"]["matched_count"] == 2
    assert report["summary"]["exact_match_count"] == 1
    assert report["summary"]["fuzzy_match_count"] == 1
    assert report["summary"]["kaysis_only_count"] == 1
    assert report["summary"]["master_only_count"] == 1

    matched_names = {item["master_name"]: item["match_type"] for item in report["matched"]}
    assert matched_names["Adalet Bakanlığı"] == "exact"
    assert matched_names["Bozok Üniversitesi"] == "fuzzy"

    assert report["only_in_kaysis"][0]["name"] == "UYDURMA KURUM BAŞKANLIĞI"
    assert report["only_in_master"][0]["name"] == "Danıştay Başkanlığı"
    assert Path(module.RECONCILIATION_FILE).exists()
