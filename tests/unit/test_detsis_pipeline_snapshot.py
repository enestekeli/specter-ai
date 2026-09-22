from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from bs4 import BeautifulSoup
import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "detsis"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "detsis"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"

sys.path.insert(0, str(SOURCE_DIR))

import detsis_kaysis_pipeline as pipeline_mod


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 4, 5, 10, 30, 0, tzinfo=tz)


class FakeResponse:
    def __init__(self, status_code=200, *, json_data=None, text="", headers=None):
        self.status_code = status_code
        self._json_data = json_data
        self.text = text
        self.headers = headers or {}

    def json(self):
        return self._json_data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise pipeline_mod.requests.HTTPError(response=self)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def request(self, method, url, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        return response


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def mevzuat_table_html() -> str:
    return (FIXTURES_DIR / "mevzuat_table_snapshot.html").read_text(encoding="utf-8")


def test_run_collect_master_matches_snapshot(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pipeline_mod, "datetime", FixedDateTime)
    monkeypatch.setattr(pipeline_mod, "clean_old_detsis_outputs", lambda: 2)
    monkeypatch.setattr(
        pipeline_mod,
        "fetch_total",
        lambda: {"toplamAnaKurumBirimSayisi": 3},
    )

    collect_outputs = {
        "bakanlik": (
            {
                1001: {
                    "detsisNo": 1001,
                    "birimAdi": "Ornek Bakanlik",
                    "kategoriAdi": "Bakanlik",
                    "statuAdi": "Aktif",
                    "kurumHiyerarsisi": "T.C. Ornek Bakanlik",
                },
                2002: {
                    "detsisNo": 2002,
                    "birimAdi": "Ortak Kurum",
                    "kategoriAdi": "Kurum",
                    "statuAdi": "Aktif",
                    "kurumHiyerarsisi": "T.C. Ortak Kurum",
                },
            },
            2,
        ),
        "bagimsiz_duzenleyici": (
            {
                2002: {
                    "detsisNo": 2002,
                    "birimAdi": "Ortak Kurum",
                    "kategoriAdi": "Kurum",
                    "statuAdi": "Aktif",
                    "kurumHiyerarsisi": "T.C. Ortak Kurum",
                },
                3003: {
                    "detsisNo": 3003,
                    "birimAdi": "Bagimsiz Kurum",
                    "kategoriAdi": "Kurulus",
                    "statuAdi": "Aktif",
                    "kurumHiyerarsisi": "T.C. Bagimsiz Kurum",
                },
            },
            2,
        ),
    }

    monkeypatch.setattr(
        pipeline_mod,
        "collect",
        lambda **kwargs: collect_outputs["bagimsiz_duzenleyici"]
        if kwargs["kategori_id"] == 210
        else collect_outputs["bakanlik"],
    )

    saved_payloads = {}
    monkeypatch.setattr(
        pipeline_mod,
        "save_json",
        lambda path, payload: saved_payloads.__setitem__(Path(path).name, payload),
    )

    master, summary = pipeline_mod.run_collect_master(
        page_size=100,
        presets=["bakanlik", "bagimsiz_duzenleyici"],
        clean=True,
    )

    assert {"master": master, "summary": summary} == load_snapshot("detsis_pipeline_collect_sample.json")
    assert saved_payloads["detsis_master_kurumlar.json"] == master
    assert saved_payloads["detsis_master_kurumlar_ozet.json"] == summary


def test_build_mevzuat_summary_matches_snapshot(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(pipeline_mod, "datetime", FixedDateTime)

    detail = {
        "1001": {
            "source_presets": ["bakanlik"],
            "mevzuat_var": True,
            "mevzuat_row_count": 5,
        },
        "2002": {
            "source_presets": ["bakanlik"],
            "mevzuat_var": False,
            "mevzuat_row_count": 0,
        },
        "3003": {
            "source_presets": ["bagimsiz_duzenleyici"],
            "mevzuat_var": False,
            "mevzuat_row_count": 0,
            "error": "timeout",
        },
    }

    summary = pipeline_mod.build_mevzuat_summary(detail)

    assert summary == load_snapshot("detsis_pipeline_mevzuat_sample.json")


def test_mevzuat_table_detection_and_count(mevzuat_table_html: str):
    soup = BeautifulSoup(mevzuat_table_html, "html.parser")
    tables = soup.find_all("table")

    assert pipeline_mod.is_mevzuat_table(tables[0]) is True
    assert pipeline_mod.count_mevzuat_rows(tables[0]) == 2
    assert pipeline_mod.is_mevzuat_table(tables[1]) is False
    assert pipeline_mod.count_mevzuat_rows(tables[1]) == 2


def test_request_with_retry_retries_and_returns(monkeypatch: pytest.MonkeyPatch):
    retry_error = pipeline_mod.requests.HTTPError(response=FakeResponse(status_code=503))
    client = FakeClient([retry_error, FakeResponse(status_code=200, json_data={"ok": True})])
    sleeps = []

    monkeypatch.setattr("specter.core.http.random.uniform", lambda a, b: 0.0)
    monkeypatch.setattr("specter.core.http.time.sleep", lambda delay: sleeps.append(delay))

    response = pipeline_mod.request_with_retry("GET", "https://example.com", session=client)

    assert response.status_code == 200
    assert client.calls == 2
    assert sleeps == [1.0]


def test_atomic_write_bytes_replaces_existing_file(tmp_path: Path):
    target = tmp_path / "sample.bin"
    target.write_bytes(b"old")

    pipeline_mod.atomic_write_bytes(target, b"new-content")

    assert target.read_bytes() == b"new-content"
    assert not target.with_suffix(target.suffix + ".part").exists()
