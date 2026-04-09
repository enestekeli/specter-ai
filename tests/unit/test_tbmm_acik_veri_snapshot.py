from __future__ import annotations

import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "tbmm_acik_veri"))
FIXTURES = ROOT / "tests" / "fixtures" / "tbmm_acik_veri"

import tbmm_acik_veri_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def load_json_fixture(name: str) -> dict:
    return json.loads(load_fixture(name))


def test_parse_son_tutanak_page_extracts_ham_links():
    items = mod.parse_son_tutanak_page(load_fixture("son_tutanak_page_snapshot.html"))

    assert len(items) == 2
    assert items[0]["category"] == "son_tutanak"
    assert items[0]["download_url"].endswith(".docx")
    assert items[1]["download_url"].endswith(".html")
    assert items[0]["donem"] == "28"
    assert items[0]["yasama_yili"] == "4"


def test_parse_tutanak_index_page_extracts_donem_pages():
    pages = mod.parse_tutanak_index_page(load_fixture("tutanak_index_snapshot.html"))

    assert pages == [
        {
            "donem": "28",
            "yasama_yili": "4",
            "url": "https://www.tbmm.gov.tr/Tutanaklar/DoneminTutanakMetinleri?Donem=28&YasamaYili=4",
            "label": "28. Dönem 4. Yasama Yılı",
        },
        {
            "donem": "28",
            "yasama_yili": "3",
            "url": "https://www.tbmm.gov.tr/Tutanaklar/DoneminTutanakMetinleri?Donem=28&YasamaYili=3",
            "label": "28. Dönem 3. Yasama Yılı",
        },
    ]


def test_parse_donem_tutanak_page_extracts_summary_and_vote_pages():
    items = mod.parse_donem_tutanak_page(
        load_fixture("donem_tutanak_page_snapshot.html"),
        page_url="https://www.tbmm.gov.tr/Tutanaklar/DoneminTutanakMetinleri?Donem=28&YasamaYili=3",
        donem="28",
        yasama_yili="3",
    )

    assert len(items) == 3
    assert items[0]["category"] == "tutanak_ozeti"
    assert items[0]["birlesim"] == "114"
    assert items[1]["category"] == "tutanak_ozeti"
    assert items[2]["category"] == "acik_oylama_sonucu"
    assert items[2]["download_url"].endswith("/ccc.html")


def test_parse_gelen_kagit_index_page_extracts_year_links():
    pages = mod.parse_gelen_kagitlar_index_page(load_fixture("gelen_kagit_index_snapshot.html"))

    assert pages == [
        {
            "url": "https://www.tbmm.gov.tr/Gundem/GelenKagitlarListe?OrtakDonemId=donem28&OrtakYasamaYiliId=yil4",
            "label": "28. Dönem 4. Yasama Yılı",
            "ortak_donem_id": "donem28",
            "ortak_yasama_yili_id": "yil4",
        },
        {
            "url": "https://www.tbmm.gov.tr/Gundem/GelenKagitlarListe?OrtakDonemId=donem28&OrtakYasamaYiliId=yil3",
            "label": "28. Dönem 3. Yasama Yılı",
            "ortak_donem_id": "donem28",
            "ortak_yasama_yili_id": "yil3",
        },
    ]


def test_parse_gelen_kagitlar_page_extracts_detail_pages():
    items = mod.parse_gelen_kagitlar_page(
        load_fixture("gelen_kagit_page_snapshot.html"),
        page_url="https://www.tbmm.gov.tr/Gundem/GelenKagitlarListe?OrtakDonemId=donem28&OrtakYasamaYiliId=yil3",
        ortak_donem_id="donem28",
        ortak_yasama_yili_id="yil3",
    )

    assert len(items) == 2
    assert items[0]["category"] == "gelen_kagit"
    assert items[0]["download_url"] == "https://www.tbmm.gov.tr/Gundem/GelenKagitDetay/abc"
    assert items[0]["meeting_date"] == "28/07/2020"


def test_parse_select_options_extracts_non_empty_periods():
    periods = mod.parse_select_options(load_fixture("kanun_teklifleri_form_snapshot.html"), select_name="DonemYasamaYili")

    assert periods == [
        {"value": "period-28-4", "label": "28.DÖNEM 4.Yasama Yılı"},
        {"value": "period-28-3", "label": "28.DÖNEM 3.Yasama Yılı"},
    ]


def test_parse_kanun_teklifleri_rows_extracts_pdf_and_detail_links():
    items = mod.parse_kanun_teklifleri_rows(
        load_json_fixture("kanun_teklifleri_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/Kanun-Teklifleri-Sonuc",
        period_label="28.DÖNEM 4.Yasama Yılı",
    )

    assert len(items) == 4
    assert items[0]["category"] == "kanun_teklifi_metni"
    assert items[0]["esas_no"] == "2/3626"
    assert items[0]["status"] == "KOMİSYONDA"
    assert items[0]["download_url"].endswith(".pdf")
    assert items[1]["category"] == "kanun_teklifi_detayi"
    assert items[1]["download_url"] == "https://www.tbmm.gov.tr/Yasama/KanunTeklifi/c1d16b7f-cb0c-4eba-b401-019d538df906"


def test_parse_komisyon_raporlari_rows_extracts_pdf_rows():
    items = mod.parse_komisyon_raporlari_rows(
        load_json_fixture("komisyon_raporlari_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/KomisyonRaporlari-Sonuc",
        period_label="28",
    )

    assert len(items) == 2
    assert items[0]["category"] == "komisyon_raporu"
    assert items[0]["sira_sayisi"] == "269"
    assert items[0]["status"] == "GÜNDEME GİRECEK"
    assert items[0]["download_url"].endswith(".pdf")


def test_parse_kanunlar_rows_extracts_detail_pages():
    items = mod.parse_kanunlar_rows(
        load_json_fixture("kanunlar_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/Kanun-Sorgu-Sonuc",
    )

    assert len(items) == 2
    assert items[0]["category"] == "kanun_detayi"
    assert items[0]["kanun_numarasi"] == "7577"
    assert items[0]["kabul_tarihi"] == "02/04/2026"
    assert items[0]["download_url"] == "https://www.tbmm.gov.tr/Yasama/Kanun/0A77453D-CD35-4D5C-AF98-019CAE33923C"


def test_parse_kararlar_rows_extracts_text_and_detail_links():
    items = mod.parse_kararlar_rows(
        load_json_fixture("kararlar_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/Kararlar-Sonuc",
        period_label="28.DÖNEM 4.Yasama Yılı",
    )

    assert len(items) == 4
    assert items[0]["category"] == "tbmm_karari_metni"
    assert items[0]["karar_numarasi"] == "1483"
    assert items[0]["karar_tipi"] == "Meclis Araştırması Komisyonlarına ilişkin kararlar"
    assert items[0]["download_url"].endswith(".htm")
    assert items[1]["category"] == "tbmm_karari_detayi"
    assert items[1]["download_url"] == "https://www.tbmm.gov.tr/Yasama/Karar/a5ae85d9-d2c0-41db-9792-019cbd273cda"


def test_parse_khk_rows_extracts_detail_links():
    items = mod.parse_khk_rows(
        load_json_fixture("khk_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/Khklar-Sonuc",
        period_label="28.DÖNEM 1.Yasama Yılı",
    )

    assert len(items) == 1
    assert items[0]["category"] == "khk_detayi"
    assert items[0]["status"] == "KOMİSYONDA"
    assert items[0]["download_url"] == "https://www.tbmm.gov.tr/Yasama/Khk/21037f72-c03a-483b-b2f6-0188e3c3a8b4"


def test_parse_cbk_rows_extracts_detail_links():
    items = mod.parse_cbk_rows(
        load_json_fixture("cbk_sample.json"),
        source_url="https://www.tbmm.gov.tr/Yasama/Cumhurbaskanligi-Kararnamaleri-Sonuc",
        period_label="28.DÖNEM 1.Yasama Yılı",
    )

    assert len(items) == 1
    assert items[0]["category"] == "cumhurbaskanligi_kararnamesi_detayi"
    assert items[0]["status"] == "KOMİSYONDA"
    assert items[0]["download_url"] == "https://www.tbmm.gov.tr/Yasama/CumhurbaskanligiKararnamesi/abc123"


def test_parse_komisyon_tutanak_index_page_extracts_commissions():
    pages = mod.parse_komisyon_tutanak_index_page(load_fixture("komisyon_tutanak_index_snapshot.html"))

    assert pages == [
        {
            "url": "https://www.tbmm.gov.tr/Tutanaklar/KomisyonTutanaklariDonemListele?Kodu=7&Tur=Ana",
            "komisyon_kodu": "7",
            "tur": "Ana",
            "label": "ADALET KOMİSYONU",
        },
        {
            "url": "https://www.tbmm.gov.tr/Tutanaklar/KomisyonTutanaklariDonemListele?Kodu=8&Tur=Ana",
            "komisyon_kodu": "8",
            "tur": "Ana",
            "label": "ANAYASA KOMİSYONU",
        },
    ]


def test_parse_komisyon_tutanak_donem_page_extracts_year_pages():
    pages = mod.parse_komisyon_tutanak_donem_page(
        load_fixture("komisyon_tutanak_donem_snapshot.html"),
        page_url="https://www.tbmm.gov.tr/Tutanaklar/KomisyonTutanaklariDonemListele?Kodu=7&Tur=Ana",
        komisyon_kodu="7",
        komisyon_label="ADALET KOMİSYONU",
    )

    assert pages[0]["yasama_yili"] == "4"
    assert pages[0]["donem_kodu"] == "28"
    assert pages[0]["komisyon_label"] == "ADALET KOMİSYONU"


def test_parse_komisyon_tutanak_year_page_extracts_meeting_pages():
    items = mod.parse_komisyon_tutanak_year_page(
        load_fixture("komisyon_tutanak_yil_snapshot.html"),
        page_url="https://www.tbmm.gov.tr/Tutanaklar/KomisyonTutanaklariDonemTutanaklari?Kodu=7&DonemKodu=28&YasamaYili=4",
        komisyon_label="ADALET KOMİSYONU",
        donem_kodu="28",
        yasama_yili="4",
    )

    assert len(items) == 2
    assert items[0]["category"] == "komisyon_tutanagi"
    assert items[0]["download_url"] == "https://www.tbmm.gov.tr/Tutanaklar/TutanakGoster/5323"
    assert items[0]["yasama_yili"] == "4"


def test_parse_genel_kurul_gundemi_page_extracts_html_and_pdf_links():
    items = mod.parse_genel_kurul_gundemi_page(load_fixture("genel_kurul_gundemi_snapshot.html"))

    assert len(items) == 3
    assert items[0]["category"] == "genel_kurul_gundemi"
    assert items[1]["category"] == "genel_kurul_gundemi_eki"
    assert items[1]["download_url"].endswith(".pdf")
