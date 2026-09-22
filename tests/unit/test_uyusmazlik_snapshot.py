from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "uyusmazlik"))
FIXTURES = ROOT / "tests" / "fixtures" / "uyusmazlik"

import uyusmazlik_kararlari_downloader as uy_mod


PAGE1_HTML = (FIXTURES / "page1_snapshot.html").read_text(encoding="utf-8")
PAGE2_HTML = (FIXTURES / "page2_snapshot.html").read_text(encoding="utf-8")
PAGELAST_HTML = (FIXTURES / "page_last_snapshot.html").read_text(encoding="utf-8")


def test_extract_form_state_excludes_submit_button():
    state = uy_mod.extract_form_state(PAGE1_HTML)

    assert state["__VIEWSTATE"] == "viewstate-1"
    assert state["rblSearchScope"] == "All"
    assert "btnSearch" not in state


def test_build_postback_payload_sets_event_fields():
    state = uy_mod.extract_form_state(PAGE1_HTML)
    payload = uy_mod.build_postback_payload(state, event_argument="Page$2")

    assert payload["__EVENTTARGET"] == "GridView1"
    assert payload["__EVENTARGUMENT"] == "Page$2"
    assert "btnSearch" not in payload


def test_parse_results_page_extracts_rows_and_current_page():
    items, current_page = uy_mod.parse_results_page(PAGE2_HTML)

    assert current_page == 2
    assert len(items) == 2
    assert items[0]["esas_no"] == "2026/7"
    assert items[0]["karar_no"] == "2026/58"
    assert items[0]["pdf_url"] == "https://kararlar.uyusmazlik.gov.tr/Uploads/2026-7.pdf"


def test_detect_total_pages_uses_last_page_postback(monkeypatch):
    monkeypatch.setattr(uy_mod, "postback_from_state", lambda state, event_argument: PAGELAST_HTML)

    total_pages = uy_mod.detect_total_pages({"__VIEWSTATE": "x"})

    assert total_pages == 740


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False)

    assert uy_mod.is_full_scope_run(args) is False


def test_classify_decision_text_extracts_gorev_and_adli():
    text = """
    T.C. UYUŞMAZLIK MAHKEMESİ
    OLUMLU GÖREV UYUŞMAZLIĞI
    ÖZET: ... davanın, ADLİ YARGI YERİNDE görülmesi gerektiği hk.
    """

    result = uy_mod.classify_decision_text(text)

    assert result["uyusmazlik_turu"] == "gorev_uyusmazligi"
    assert result["uyusmazlik_polaritesi"] == "olumlu"
    assert result["sonuc_yargi_kolu"] == "adli"
    assert "adli" in result["yargi_kollari"]


def test_classify_decision_text_extracts_hukum_and_vergi():
    text = """
    Uyuşmazlık Mahkemesi
    OLUMSUZ HÜKÜM UYUŞMAZLIĞI
    ÖZET: ... vergi mahkemesi kararı ile asliye hukuk mahkemesi kararı arasında ...
    davanın VERGİ YARGI YERİNDE görülmesi gerektiği hk.
    """

    result = uy_mod.classify_decision_text(text)

    assert result["uyusmazlik_turu"] == "hukum_uyusmazligi"
    assert result["uyusmazlik_polaritesi"] == "olumsuz"
    assert result["sonuc_yargi_kolu"] == "vergi"
    assert "vergi" in result["yargi_kollari"]
    assert "adli" in result["yargi_kollari"]
