from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "aym"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "aym_siyasi_parti"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"

sys.path.insert(0, str(SOURCE_DIR))

import aym_siyasi_parti_downloader as sp_mod


class FakeResponse:
    def __init__(self, text: str):
        self.text = text


@pytest.fixture(scope="module")
def list_page_html() -> str:
    return (FIXTURES_DIR / "list_page_snapshot.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def detail_page_html() -> str:
    return (FIXTURES_DIR / "detail_page_snapshot.html").read_text(encoding="utf-8")


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


def test_parse_list_page_matches_snapshot(list_page_html: str):
    assert sp_mod.parse_list_page(list_page_html) == load_snapshot("aym_siyasi_parti_list_page_sample.json")


def test_parse_detail_page_matches_snapshot(detail_page_html: str):
    assert sp_mod.parse_detail_page(detail_page_html, "2024", "12", "1") == load_snapshot(
        "aym_siyasi_parti_detail_page_sample.json"
    )


def test_get_total_pages_matches_snapshot(monkeypatch: pytest.MonkeyPatch, list_page_html: str):
    monkeypatch.setattr(sp_mod, "get_with_retry", lambda session, url, **kwargs: FakeResponse(list_page_html))

    total_records, total_pages, page_size = sp_mod.get_total_pages(object())

    assert {
        "total_records": total_records,
        "total_pages": total_pages,
        "page_size": page_size,
    } == load_snapshot("aym_siyasi_parti_total_pages_sample.json")


def test_fetch_list_page_raises_for_empty_non_last_page(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(sp_mod, "get_with_retry", lambda session, url, **kwargs: FakeResponse("<html></html>"))

    with pytest.raises(ValueError, match="boş parse edildi|bos parse edildi"):
        sp_mod.fetch_list_page(object(), page=1, total_pages=3)
