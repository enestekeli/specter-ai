from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE_DIR = ROOT / "sources" / "aym"
FIXTURES_DIR = ROOT / "tests" / "fixtures" / "aym_bireysel_emsal"

sys.path.insert(0, str(SOURCE_DIR))

import aym_bireysel_emsal_downloader as bb_mod


def test_parse_index_page_extracts_categories():
    html = (FIXTURES_DIR / "index_page_snapshot.html").read_text(encoding="utf-8")

    assert bb_mod.parse_index_page(html) == [
        {
            "key": "dusme",
            "label": "DUSME",
            "url": "https://www.anayasa.gov.tr/tr/bireysel-basvuru/bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/dusme/",
        },
        {
            "key": "sure-asimi",
            "label": "SURE ASIMI",
            "url": "https://www.anayasa.gov.tr/tr/bireysel-basvuru/bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/sure-asimi/",
        },
    ]


def test_parse_category_page_extracts_decision_links():
    html = (FIXTURES_DIR / "category_page_snapshot.html").read_text(encoding="utf-8")

    parsed = bb_mod.parse_category_page(
        html,
        category_url="https://www.anayasa.gov.tr/tr/bireysel-basvuru/bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/dusme/",
        category_key="dusme",
        category_label="DUSME",
    )

    assert parsed == [
        {
            "item_id": "aym_bb_2012_69",
            "doc_id": "aym_bb_2012_69",
            "application_year": "2012",
            "application_number": "69",
            "application_no": "2012/69",
            "category": "dusme",
            "category_label": "DUSME",
            "subtopic": "Feragat",
            "source_url": "https://www.anayasa.gov.tr/tr/bireysel-basvuru/bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/dusme/",
            "download_url": "https://kararlarbilgibankasi.anayasa.gov.tr/BB/2012/69",
            "record_type": "json",
            "title": "AYM Bireysel Basvuru 2012/69",
        },
        {
            "item_id": "aym_bb_2014_17466",
            "doc_id": "aym_bb_2014_17466",
            "application_year": "2014",
            "application_number": "17466",
            "application_no": "2014/17466",
            "category": "dusme",
            "category_label": "DUSME",
            "subtopic": "Basvurucunun Olumu",
            "source_url": "https://www.anayasa.gov.tr/tr/bireysel-basvuru/bireysel-basvuru-kabul-edilebilirlik-kriterlerine-ait-emsal-kararlar/dusme/",
            "download_url": "https://kararlarbilgibankasi.anayasa.gov.tr/BB/2014/17466",
            "record_type": "json",
            "title": "AYM Bireysel Basvuru 2014/17466",
        },
    ]


def test_parse_detail_page_extracts_structured_payload():
    html = (FIXTURES_DIR / "detail_page_snapshot.html").read_text(encoding="utf-8")

    parsed = bb_mod.parse_detail_page(
        html,
        decision_url="https://kararlarbilgibankasi.anayasa.gov.tr/BB/2014/17466",
    )

    assert parsed["title_line"] == "SADET BECERIKLI BASVURUSU"
    assert parsed["application_no"] == "2014/17466"
    assert parsed["application_name"] == "SADET BECERIKLI"
    assert parsed["application_date"] == "2014-10-27"
    assert parsed["decision_date"] == "2018-05-23"
    assert parsed["chamber"] == "Birinci Bolum"
    assert parsed["decision_type"] == "Kabul Edilemezlik vd."
    assert parsed["pdf_url"] == "https://kararlarbilgibankasi.anayasa.gov.tr/Basvurular/tr/pdf/2014-17466.pdf"
    assert parsed["applicants"] == ["Sadet BECERIKLI"]
    assert parsed["counsels"] == ["Av. Kutsal HADIOGLU"]
    assert parsed["rapporteurs"] == ["Gokce GULTEKIN YILMAZ"]
    assert parsed["review_results"] == [
        {
            "Hak": "Adil yargilanma hakki",
            "Mudahale Iddiasi": "Makul surede yargilanma",
            "Sonuc": "Dusme",
            "Giderim": "",
        }
    ]
    assert parsed["section_headings"] == [
        "I. BASVURUNUN KONUSU",
        "II. BASVURU SURECI",
        "V. HUKUM",
    ]
    assert "1. Basvuru, makul surede yargilanma hakkinin ihlal edildigi iddiasina iliskindir." in parsed["decision_text"]
