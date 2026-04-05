from __future__ import annotations

import json
import sys
import types
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "kms"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "kaysis"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"

sys.path.insert(0, str(SOURCE_DIR))

kaysis_common_stub = types.ModuleType("kaysis_common")
kaysis_common_stub.build_session = lambda *args, **kwargs: object()
kaysis_common_stub.safe_get = lambda *args, **kwargs: None
sys.modules.setdefault("kaysis_common", kaysis_common_stub)

import mevzuat_downloader as mevzuat_mod


class FakeResponse:
    def __init__(self, text: str):
        self.text = text
        self.encoding = None


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 4, 5, 10, 30, 0, tzinfo=tz)


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def panel_html() -> str:
    return (FIXTURES_DIR / "kurum_page_panel_snapshot.html").read_text(encoding="utf-8")


def test_fetch_kurum_doc_list_matches_snapshot(monkeypatch: pytest.MonkeyPatch, panel_html: str):
    monkeypatch.setattr(
        mevzuat_mod,
        "safe_get",
        lambda session, url, delay_min=None, delay_max=None, stream=False: FakeResponse(panel_html),
    )

    docs = mevzuat_mod.fetch_kurum_doc_list(object(), "24301050")

    assert docs == load_snapshot("mevzuat_doc_list_sample.json")


def test_coverage_report_finalize_matches_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mevzuat_mod, "datetime", FixedDateTime)

    report_path = tmp_path / "coverage_report.json"
    report = mevzuat_mod.CoverageReport(report_path)
    report.add(
        {
            "kurum_id": "100",
            "kurum_adi": "Ornek Kurum A",
            "expected_count": 2,
            "parsed_count": 2,
            "ok": 2,
            "skip": 0,
            "duplicate": 0,
            "fail": 0,
            "unknown_type": 0,
            "write_error": 0,
            "empty_html": 0,
            "status_total": 2,
            "delta": 0,
            "coverage_status": "tam",
            "has_failures": False,
        }
    )
    report.add(
        {
            "kurum_id": "200",
            "kurum_adi": "Ornek Kurum B",
            "expected_count": 2,
            "parsed_count": 3,
            "ok": 1,
            "skip": 1,
            "duplicate": 1,
            "fail": 1,
            "unknown_type": 1,
            "write_error": 0,
            "empty_html": 0,
            "status_total": 4,
            "delta": 1,
            "coverage_status": "fazla",
            "has_failures": True,
        }
    )

    report.finalize()

    assert json.loads(report_path.read_text(encoding="utf-8")) == load_snapshot(
        "mevzuat_coverage_report_sample.json"
    )


def test_helper_outputs_match_snapshot(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mevzuat_mod, "datetime", FixedDateTime)

    output = {
        "slugify": mevzuat_mod.slugify("Sağlık Bakanlığı / Test Şube"),
        "detect_kategori": {
            "Kurum Yönetmelikleri12": mevzuat_mod.detect_kategori("Kurum Yönetmelikleri12"),
            "Genelgeler1": mevzuat_mod.detect_kategori("Genelgeler1"),
            "Bilinmeyen Baslik": mevzuat_mod.detect_kategori("Bilinmeyen Baslik"),
        },
        "parse_rg_info": {
            "with_value": list(mevzuat_mod.parse_rg_info("Resmi Gazete: 08.05.2024 - 32540")),
            "without_value": list(mevzuat_mod.parse_rg_info("RG bilgisi yok")),
        },
        "parse_mevzuat_no": {
            "with_value": mevzuat_mod.parse_mevzuat_no("4/12578 Ek"),
            "without_value": mevzuat_mod.parse_mevzuat_no("Ek-1"),
        },
        "is_manifest_fresh": {
            "fresh": mevzuat_mod.is_manifest_fresh("2026-04-05T09:00:00", 1),
            "expired": mevzuat_mod.is_manifest_fresh("2026-04-01T09:00:00", 1),
            "ttl_zero": mevzuat_mod.is_manifest_fresh("2026-04-05T09:00:00", 0),
            "invalid": mevzuat_mod.is_manifest_fresh("not-a-date", 3),
        },
    }

    assert output == load_snapshot("mevzuat_helpers_sample.json")
