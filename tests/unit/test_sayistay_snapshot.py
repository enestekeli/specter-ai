from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "sayistay"))
FIXTURES = ROOT / "tests" / "fixtures" / "sayistay"

import sayistay_kararlari_downloader as say_mod


DAIRE_SAMPLE = json.loads((FIXTURES / "daire_datatables_sample.json").read_text(encoding="utf-8"))["data"][0]
TEMYIZ_SAMPLE = json.loads((FIXTURES / "temyiz_datatables_sample.json").read_text(encoding="utf-8"))["data"][0]
GENEL_KURUL_SAMPLE = json.loads((FIXTURES / "genel_kurul_datatables_sample.json").read_text(encoding="utf-8"))["data"][0]
DAIRE_DETAIL_HTML = (FIXTURES / "daire_detail_sample.html").read_text(encoding="utf-8")
GENEL_KURUL_DETAIL_HTML = (FIXTURES / "genel_kurul_detail_sample.html").read_text(encoding="utf-8")


def test_parse_daire_record_extracts_core_fields():
    parsed = say_mod.parse_daire_record(DAIRE_SAMPLE)

    assert parsed["doc_id"] == "sayistay_daire_40080"
    assert parsed["karar_tarihi"] == "2025-12-23"
    assert parsed["detail_url"] == "https://www.sayistay.gov.tr/KararlarDaire/Detay/40080/"


def test_parse_temyiz_record_extracts_core_fields():
    parsed = say_mod.parse_temyiz_record(TEMYIZ_SAMPLE)

    assert parsed["doc_id"] == "sayistay_temyiz_32329"
    assert parsed["karar_tarihi"] == "2025-12-10"
    assert parsed["detail_url"] == "https://www.sayistay.gov.tr/KararlarTemyiz/Detay/32329/"


def test_parse_genel_kurul_record_extracts_core_fields():
    parsed = say_mod.parse_genel_kurul_record(GENEL_KURUL_SAMPLE)

    assert parsed["doc_id"] == "sayistay_genel_kurul_371"
    assert parsed["karar_tarihi"] == "2024-02-15"
    assert parsed["detail_url"] == "https://www.sayistay.gov.tr/KararlarGenelKurul/Detay/371/"


def test_parse_detail_html_extracts_metin_and_labels():
    parsed = say_mod.parse_detail_html(
        DAIRE_DETAIL_HTML,
        detail_url="https://www.sayistay.gov.tr/KararlarDaire/Detay/40080/",
        item={"title": "Daire 4 Karari 347", "karar_no": "347", "ilam_no": "350", "konu": ""},
    )

    assert parsed["karar_no"] == "347"
    assert parsed["ilam_no"] == "350"
    assert "KURU" in parsed["content_text"]


def test_parse_detail_html_handles_genel_kurul_shape():
    parsed = say_mod.parse_detail_html(
        GENEL_KURUL_DETAIL_HTML,
        detail_url="https://www.sayistay.gov.tr/KararlarGenelKurul/Detay/371/",
        item={"title": "Genel Kurul Karari 52/1", "karar_no": "52", "ilam_no": "1", "konu": ""},
    )

    assert parsed["karar_no"] == "52/1"
    assert parsed["konu"] == "Genel kurul konu basligi"
    assert "Genel kurul kararinin tam metni" in parsed["content_text"]


def test_extract_form_payload_reads_antiforgery_token():
    html = """
    <form id="frmKararlarTemyizAra">
      <input name="KararlarTemyizAra.TEMYIZKARAR" value="" />
      <input name="__RequestVerificationToken" value="token-1" />
      <select name="KararlarTemyizAra.ILAMDAIRESI"><option value=""></option></select>
    </form>
    """
    payload = say_mod.extract_form_payload(html, form_prefix="KararlarTemyizAra")

    assert payload["__RequestVerificationToken"] == "token-1"
    assert "KararlarTemyizAra.ILAMDAIRESI" in payload


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, category="")

    assert say_mod.is_full_scope_run(args) is False
