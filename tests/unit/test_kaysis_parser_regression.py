"""
Regression tests for KAYSIS/KMS HTML parsers.
Calistir: pytest tests/unit/test_kaysis_parser_regression.py -v
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
KMS_SOURCE_DIR = ROOT / "sources" / "kms"
TOOLS_DIR = ROOT / "tools"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "kaysis"
WORKTREE_SCRAPER = ROOT / ".claude" / "worktrees" / "happy-mendeleev" / "scrapers" / "kaysis_kurum_scraper.py"

sys.path.insert(0, str(KMS_SOURCE_DIR))
sys.path.insert(0, str(TOOLS_DIR))

import types

kaysis_common_stub = types.ModuleType("kaysis_common")
kaysis_common_stub.build_session = lambda *args, **kwargs: object()
kaysis_common_stub.load_json = lambda *args, **kwargs: {}
kaysis_common_stub.safe_get = lambda *args, **kwargs: None
kaysis_common_stub.safe_post = lambda *args, **kwargs: None
kaysis_common_stub.save_json = lambda *args, **kwargs: None
sys.modules["kaysis_common"] = kaysis_common_stub

import kaysis_mevzuat_filter as filter_mod
import mevzuat_downloader as downloader_mod


def load_worktree_module():
    spec = importlib.util.spec_from_file_location("kaysis_kurum_scraper_worktree", WORKTREE_SCRAPER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def kurum_scraper_mod():
    return load_worktree_module()


@pytest.fixture(scope="module")
def panel_html() -> str:
    return (FIXTURES_DIR / "kurum_page_panel_snapshot.html").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def uncategorized_html() -> str:
    return (FIXTURES_DIR / "kurum_page_uncategorized_snapshot.html").read_text(encoding="utf-8")


class FakeResponse:
    def __init__(self, text: str):
        self.text = text
        self.encoding = None


class TestFilterCountMevzuat:
    def test_h3_counts_are_summed_from_snapshot(self, panel_html):
        assert filter_mod.count_mevzuat(panel_html) == 3

    def test_trmain_fallback_is_used_when_h3_missing(self, uncategorized_html):
        assert filter_mod.count_mevzuat(uncategorized_html) == 1

    def test_filter_inspection_reports_dual_signal(self, panel_html):
        inspection = filter_mod.inspect_mevzuat_page(panel_html)

        assert inspection["count"] == 3
        assert inspection["h3_count"] == 3
        assert inspection["row_count"] == 3
        assert inspection["signal"] == "h3+rows"
        assert inspection["mismatch"] is False


class TestKurumScraperParse:
    def test_parse_kurum_page_extracts_categories_and_rows(self, kurum_scraper_mod, panel_html):
        result = kurum_scraper_mod.parse_kurum_page(panel_html, 24301050, "Ornek Kurum")

        assert sorted(result["mevzuat"].keys()) == ["Genelgeler", "Kurum Yönetmelikleri"]
        assert len(result["mevzuat"]["Kurum Yönetmelikleri"]) == 2
        assert len(result["mevzuat"]["Genelgeler"]) == 1

        first_doc = result["mevzuat"]["Kurum Yönetmelikleri"][0]
        assert first_doc["belge_id"] == 40001
        assert first_doc["baslik"] == "Kurum Yönetmeliği Birinci Madde"
        assert first_doc["belge_no"] == "123"
        assert first_doc["resmi_gazete_tarih"] == "08.05.2024"
        assert first_doc["resmi_gazete_sayi"] == "32540"

    def test_parse_kurum_page_falls_back_to_uncategorized_rows(self, kurum_scraper_mod, uncategorized_html):
        result = kurum_scraper_mod.parse_kurum_page(uncategorized_html, 24301050, "Ornek Kurum")

        assert list(result["mevzuat"].keys()) == ["Genel Mevzuat"]
        assert result["mevzuat"]["Genel Mevzuat"][0]["belge_id"] == 70001


class TestDownloaderParse:
    def test_fetch_kurum_doc_list_preserves_h3_category_context(self, monkeypatch, panel_html):
        def fake_safe_get(session, url, delay_min=None, delay_max=None, stream=False):
            return FakeResponse(panel_html)

        monkeypatch.setattr(downloader_mod, "safe_get", fake_safe_get)

        docs = downloader_mod.fetch_kurum_doc_list(object(), "24301050")

        assert len(docs) == 3
        assert [doc["kategori"] for doc in docs] == ["yonetmelik", "yonetmelik", "genelge"]
        assert docs[0]["doc_id"] == "40001"
        assert docs[0]["baslik"] == "Kurum Yönetmeliği Birinci Madde"
        assert docs[0]["rg_tarih"] == "2024-05-08"
        assert docs[0]["rg_sayi"] == "32540"
        assert docs[0]["mevzuat_no"] == "4/12578"
        assert docs[2]["kms_url"].endswith("/50001")

    def test_fetch_kurum_doc_list_ignores_rows_without_goster_link(self, monkeypatch):
        html = """
        <html><body>
          <h3>Genelgeler1</h3>
          <tr class="trMain"><td>Linksiz satir</td></tr>
          <tr class="trMain">
            <td><a href="/Home/Goster/90001">9</a><a href="/Home/Goster/90001">Gecerli Genelge</a></td>
          </tr>
        </body></html>
        """

        monkeypatch.setattr(
            downloader_mod,
            "safe_get",
            lambda session, url, delay_min=None, delay_max=None, stream=False: FakeResponse(html),
        )

        docs = downloader_mod.fetch_kurum_doc_list(object(), "24301050")

        assert len(docs) == 1
        assert docs[0]["doc_id"] == "90001"
        assert docs[0]["kategori"] == "genelge"
