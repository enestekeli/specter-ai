from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "mevzuatgov"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"

sys.path.insert(0, str(SOURCE_DIR))

aiofiles_stub = types.ModuleType("aiofiles")


class _DummyAsyncFile:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def write(self, data):
        return None


def _dummy_open(*args, **kwargs):
    return _DummyAsyncFile()


aiofiles_stub.open = _dummy_open
sys.modules.setdefault("aiofiles", aiofiles_stub)

aiohttp_stub = types.ModuleType("aiohttp")


class _DummyTimeout:
    def __init__(self, *args, **kwargs):
        pass


class _DummyConnector:
    def __init__(self, *args, **kwargs):
        pass


class _DummyClientSession:
    pass


aiohttp_stub.ClientTimeout = _DummyTimeout
aiohttp_stub.TCPConnector = _DummyConnector
aiohttp_stub.ClientSession = _DummyClientSession
sys.modules.setdefault("aiohttp", aiohttp_stub)

import mevzuatgov as mevzuatgov_mod


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 4, 5, 10, 30, 0, tzinfo=tz)


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


def test_helper_outputs_match_snapshot(monkeypatch):
    monkeypatch.setattr(mevzuatgov_mod, "datetime", FixedDateTime)

    valid_html = b"""
    <html><body>
      <h1>Mevzuat No 123</h1>
      <p>Madde 1 - Deneme metni.</p>
      <p>Resmi Gazete Tarihi: 01.01.2024</p>
      <p>Madde 1 - Deneme metni.</p>
    </body></html>
    """
    invalid_html = b"<html><body>Bakim calismasi vardir</body></html>"

    output = {
        "slugify": mevzuatgov_mod.slugify("Cumhurbaşkanlığı Genelgesi / Örnetk"),
        "parse_date_dmY": {
            "with_value": mevzuatgov_mod.parse_date_dmY("08.05.2024"),
            "without_value": mevzuatgov_mod.parse_date_dmY(""),
        },
        "tur_info": {
            "known_slug": mevzuatgov_mod.tur_slug_for(22),
            "known_name": mevzuatgov_mod.tur_adi_for(22),
            "unknown_slug": mevzuatgov_mod.tur_slug_for(99),
            "unknown_name": mevzuatgov_mod.tur_adi_for(99),
        },
        "validation": {
            "pdf": mevzuatgov_mod.validate_pdf(b"%PDF-1.7 content"),
            "doc_zip": mevzuatgov_mod.validate_doc(b"PK\x03\x04rest"),
            "doc_html": mevzuatgov_mod.validate_doc(b"<html>not a doc</html>"),
            "html_valid": mevzuatgov_mod.validate_html_document(valid_html),
            "html_invalid": mevzuatgov_mod.validate_html_document(invalid_html),
            "html_text": mevzuatgov_mod.extract_text_from_html(valid_html),
            "failures": {
                "request_failed": mevzuatgov_mod.classify_fetch_failure(None, None),
                "no_file": mevzuatgov_mod.classify_fetch_failure(404, None),
                "maintenance_status": mevzuatgov_mod.classify_fetch_failure(503, None),
                "blocked": mevzuatgov_mod.classify_fetch_failure(429, None),
                "html_error": mevzuatgov_mod.classify_fetch_failure(200, b"<html>error page</html>"),
                "maintenance_html": mevzuatgov_mod.classify_fetch_failure(200, b"<html>Bakim</html>"),
                "invalid_empty": mevzuatgov_mod.classify_fetch_failure(200, b""),
            },
        },
    }

    assert output == load_snapshot("mevzuatgov_helpers_sample.json")


def test_build_dt_body_matches_snapshot():
    assert mevzuatgov_mod.build_dt_body(200, 100, draw=3) == load_snapshot("mevzuatgov_dt_body_sample.json")


def test_build_meta_matches_snapshot(monkeypatch):
    monkeypatch.setattr(mevzuatgov_mod, "datetime", FixedDateTime)

    doc = {
        "doc_id": "22.5.123",
        "tur_kodu": 22,
        "mevzuat_no": "123",
        "mevzuat_tertip": "5",
        "mevzuat_adi": "Örnek Cumhurbaşkanlığı Genelgesi",
        "rg_tarihi": "2024-05-08",
        "rg_sayisi": "32540",
        "kabul_tarihi": "2024-05-01",
        "pdf_url": "https://www.mevzuat.gov.tr/MevzuatMetin/22.5.123.pdf",
    }

    meta = mevzuatgov_mod._build_meta(
        doc,
        "cb_genelge",
        "pdf",
        4096,
        duplicate_of="data/raw/mevzuatgov/cb_genelge/22_5_122.pdf",
    )

    assert meta == load_snapshot("mevzuatgov_meta_sample.json")


def test_coverage_report_finalize_matches_snapshot(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(mevzuatgov_mod, "datetime", FixedDateTime)

    report = mevzuatgov_mod.CoverageReport(tmp_path / "mevzuatgov_coverage.json")
    per_type = [
        {
            "tur_kodu": 3,
            "tur_adi": "Yönetmelik",
            "tur_slug": "yonetmelik",
            "expected_count": 2,
            "processed_count": 2,
            "ok": 1,
            "updated": 0,
            "skip": 1,
            "duplicate": 0,
            "no_file": 0,
            "request_failed": 0,
            "maintenance": 0,
            "html_error": 0,
            "blocked": 0,
            "invalid_response": 0,
            "failed": 0,
            "write_error": 0,
            "coverage_status": "tam",
        },
        {
            "tur_kodu": 22,
            "tur_adi": "Cumhurbaşkanlığı Genelgesi",
            "tur_slug": "cb_genelge",
            "expected_count": 3,
            "processed_count": 4,
            "ok": 1,
            "updated": 1,
            "skip": 0,
            "duplicate": 1,
            "no_file": 0,
            "request_failed": 0,
            "maintenance": 0,
            "html_error": 0,
            "blocked": 0,
            "invalid_response": 0,
            "failed": 1,
            "write_error": 0,
            "coverage_status": "fazla",
        },
    ]
    summary = {
        "listed_count": 5,
        "expected_count": 5,
        "processed_count": 6,
        "ok": 2,
        "updated": 1,
        "skip": 1,
        "duplicate": 1,
        "no_file": 0,
        "request_failed": 0,
        "maintenance": 0,
        "html_error": 0,
        "blocked": 0,
        "invalid_response": 0,
        "failed": 1,
        "coverage_tam": 1,
        "coverage_eksik": 0,
        "coverage_fazla": 1,
    }

    asyncio.run(report.finalize(per_type=per_type, summary=summary))

    assert json.loads(report.path.read_text(encoding="utf-8")) == load_snapshot(
        "mevzuatgov_coverage_report_sample.json"
    )
