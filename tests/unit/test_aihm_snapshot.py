from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "aihm"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "aihm"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"

sys.path.insert(0, str(SOURCE_DIR))

import aihm_downloader as aihm_mod


class FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload
        self.status_code = 200

    def json(self) -> dict:
        return self._payload


class FakeCheckpoint:
    def __init__(self, karar_set: set[str]):
        self.karar_set = karar_set


@pytest.fixture(scope="module")
def search_results_payload() -> dict:
    return json.loads((FIXTURES_DIR / "search_results_snapshot.json").read_text(encoding="utf-8"))


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


def test_fetch_results_page_matches_snapshot(monkeypatch: pytest.MonkeyPatch, search_results_payload: dict):
    captured: dict = {}

    def fake_request_with_retry(session, method, url, **kwargs):
        captured["method"] = method
        captured["url"] = url
        captured["params"] = kwargs["params"]
        return FakeResponse(search_results_payload)

    monkeypatch.setattr(aihm_mod, "request_with_retry", fake_request_with_retry)

    total, parsed = aihm_mod.fetch_results_page(object(), 1)

    assert total == 205
    assert parsed == load_snapshot("aihm_fetch_results_sample.json")
    assert captured["method"] == "GET"
    assert captured["url"] == aihm_mod.SEARCH_URL
    assert captured["params"] == aihm_mod.build_search_params(0, aihm_mod.PAGE_SIZE)


def test_get_total_pages_matches_snapshot(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        aihm_mod,
        "fetch_results_page",
        lambda session, page: (205, [{"karar_id": "001-230001"}, {"karar_id": "001-230002"}]),
    )

    total_records, total_pages = aihm_mod.get_total_pages(object())

    assert {
        "total_records": total_records,
        "total_pages": total_pages,
    } == load_snapshot("aihm_total_pages_sample.json")


def test_validate_coverage_writes_expected_missing_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    missing_report_file = tmp_path / "missing_aihm.json"
    monkeypatch.setattr(aihm_mod, "MISSING_REPORT_FILE", missing_report_file)

    aihm_mod._validate_coverage(
        discovered_ids={"001-230001", "001-230002"},
        page_to_ids={1: ["001-230001", "001-230002"]},
        page_counts={1: 2, 103: 2},
        total_records=205,
        total_pages=103,
        page_size=2,
        checkpoint=FakeCheckpoint({"001-230001"}),
    )

    assert json.loads(missing_report_file.read_text(encoding="utf-8")) == load_snapshot(
        "aihm_missing_report_sample.json"
    )


def test_compute_backoff_prefers_retry_after():
    # _compute_backoff aihm'den core'a taşındı; core'un davranışını doğrula
    from specter.core.http import _parse_retry_after
    assert _parse_retry_after("7.5") == 7.5
