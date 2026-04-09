from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "resmi_gazete"))
FIXTURES = ROOT / "tests" / "fixtures" / "resmi_gazete"

import resmi_gazete_arsiv_downloader as mod


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_build_daily_url_uses_archive_pattern():
    assert mod.build_daily_url(date(2026, 4, 9)) == "https://www.resmigazete.gov.tr/eskiler/2026/04/20260409.htm"


def test_parse_daily_listing_extracts_main_issue_and_documents():
    items = mod.parse_daily_listing(
        load_fixture("daily_issue_snapshot.html"),
        issue_date=date(2026, 4, 9),
        base_url="https://www.resmigazete.gov.tr/eskiler/2026/04/20260409.htm",
    )

    assert len(items) == 6
    assert items[0]["issue_number"] == "33219"
    assert items[0]["download_url"].endswith("20260409.pdf")
    assert items[1]["record_type"] == "html"
    assert items[4]["record_type"] == "pdf"
    assert all("main.aspx" not in item["download_url"] for item in items)


def test_parse_daily_listing_classifies_change_kinds():
    items = mod.parse_daily_listing(
        load_fixture("daily_issue_snapshot.html"),
        issue_date=date(2026, 4, 9),
        base_url="https://www.resmigazete.gov.tr/eskiler/2026/04/20260409.htm",
    )

    by_url = {item["download_url"].rsplit("/", 1)[-1]: item for item in items}
    assert by_url["20260409.pdf"]["change_kind"] == "gunluk_sayi"
    assert by_url["20260409-1.htm"]["change_kind"] == "degisiklik"
    assert by_url["20260409-2.htm"]["change_kind"] == "yeni_mevzuat"
    assert by_url["20260409-3.htm"]["change_kind"] == "yururlukten_kaldirma"
    assert by_url["20260409-18.pdf"]["change_kind"] == "diger"


def test_build_change_summary_groups_documents():
    items = mod.parse_daily_listing(
        load_fixture("daily_issue_snapshot.html"),
        issue_date=date(2026, 4, 9),
        base_url="https://www.resmigazete.gov.tr/eskiler/2026/04/20260409.htm",
    )
    summary = mod.build_change_summary(items)

    assert summary["counts"]["gunluk_sayi"] == 1
    assert summary["counts"]["degisiklik"] == 1
    assert summary["counts"]["yeni_mevzuat"] == 1
    assert summary["counts"]["yururlukten_kaldirma"] == 1


def test_build_change_bundles_summary_groups_same_target_norm():
    items = [
        {
            "change_findings": [
                {
                    "finding_type": "amendment",
                    "operation": "fikra_eklendi",
                    "source_doc_id": "doc1",
                    "issue_date": "2026-04-09",
                    "issue_number": "33219",
                    "source_title": "Belge 1",
                    "target_name": "ornek yonetmelik",
                    "target_article": "31",
                    "target_paragraph": "",
                    "target_bend": "",
                    "target_rg_date": "31 1 2018",
                    "target_rg_no": "30318",
                    "norm_fingerprint": "ornek_yonetmelik__30318__31_1_2018",
                },
                {
                    "finding_type": "amendment",
                    "operation": "ibare_degisti",
                    "source_doc_id": "doc1",
                    "issue_date": "2026-04-09",
                    "issue_number": "33219",
                    "source_title": "Belge 1",
                    "target_name": "ornek yonetmelik",
                    "target_article": "48",
                    "target_paragraph": "birinci",
                    "target_bend": "d",
                    "target_rg_date": "31 1 2018",
                    "target_rg_no": "30318",
                    "norm_fingerprint": "ornek_yonetmelik__30318__31_1_2018",
                },
            ]
        }
    ]

    payload = mod.build_change_bundles_summary(items)

    assert payload["bundle_count"] == 1
    assert payload["operation_bundle_counts"] == {"fikra_eklendi": 1, "ibare_degisti": 1}
    bundle = payload["bundles"][0]
    assert bundle["norm_fingerprint"] == "ornek_yonetmelik__30318__31_1_2018"
    assert bundle["target_name"] == "ornek yonetmelik"
    assert bundle["source_doc_ids"] == ["doc1"]
    assert bundle["articles"] == ["31", "48"]
    assert bundle["paragraphs"] == ["birinci"]
    assert bundle["bends"] == ["d"]
    assert bundle["finding_count"] == 2


def test_build_norm_timeline_summary_chains_same_norm_across_days():
    payload = mod.build_norm_timeline_summary(
        {
            "bundles": [
                {
                    "norm_fingerprint": "ornek_yonetmelik__30318__31_1_2018",
                    "target_name": "ornek yonetmelik",
                    "target_rg_no": "30318",
                    "target_rg_date": "31 1 2018",
                    "issue_date": "2026-04-09",
                    "issue_number": "33219",
                    "source_doc_ids": ["doc1"],
                    "operations": ["fikra_eklendi"],
                    "articles": ["31"],
                    "paragraphs": [],
                    "bends": [],
                    "finding_count": 1,
                },
                {
                    "norm_fingerprint": "ornek_yonetmelik__30318__31_1_2018",
                    "target_name": "ornek yonetmelik",
                    "target_rg_no": "30318",
                    "target_rg_date": "31 1 2018",
                    "issue_date": "2026-04-10",
                    "issue_number": "33220",
                    "source_doc_ids": ["doc2"],
                    "operations": ["ibare_degisti"],
                    "articles": ["48"],
                    "paragraphs": ["birinci"],
                    "bends": ["d"],
                    "finding_count": 1,
                },
            ]
        }
    )

    assert payload["timeline_count"] == 1
    timeline = payload["timelines"][0]
    assert timeline["norm_fingerprint"] == "ornek_yonetmelik__30318__31_1_2018"
    assert timeline["issue_dates"] == ["2026-04-09", "2026-04-10"]
    assert timeline["ilk_goruldu"] == "2026-04-09"
    assert timeline["son_goruldu"] == "2026-04-10"
    assert timeline["degisim_sayisi"] == 2
    assert timeline["benzersiz_operasyon_sayisi"] == 2
    assert timeline["son_olay_ozeti"] == "2026-04-10 | ibare_degisti | maddeler: 48"
    assert timeline["risk_sinyali"] == "orta"
    assert timeline["operations"] == ["fikra_eklendi", "ibare_degisti"]
    assert timeline["articles"] == ["31", "48"]
    assert [event["issue_date"] for event in timeline["events"]] == ["2026-04-09", "2026-04-10"]


def test_build_norm_watchlist_summary_filters_only_orta_ve_yuksek():
    payload = mod.build_norm_watchlist_summary(
        {
            "timelines": [
                {
                    "norm_fingerprint": "norm1",
                    "target_name": "ornek norm 1",
                    "target_rg_no": "30318",
                    "target_rg_date": "31 1 2018",
                    "ilk_goruldu": "2026-04-09",
                    "son_goruldu": "2026-04-10",
                    "degisim_sayisi": 2,
                    "benzersiz_operasyon_sayisi": 2,
                    "son_olay_ozeti": "2026-04-10 | ibare_degisti | maddeler: 48",
                    "risk_sinyali": "orta",
                },
                {
                    "norm_fingerprint": "norm2",
                    "target_name": "ornek norm 2",
                    "target_rg_no": "32154",
                    "target_rg_date": "5 4 2023",
                    "ilk_goruldu": "2026-04-09",
                    "son_goruldu": "2026-04-11",
                    "degisim_sayisi": 3,
                    "benzersiz_operasyon_sayisi": 4,
                    "son_olay_ozeti": "2026-04-11 | madde_degisti, bent_degisti | maddeler: 6, 12",
                    "risk_sinyali": "yuksek",
                },
                {
                    "norm_fingerprint": "norm3",
                    "target_name": "ornek norm 3",
                    "risk_sinyali": "dusuk",
                },
            ]
        }
    )

    assert payload["watch_count"] == 2
    assert payload["risk_counts"] == {"orta": 1, "yuksek": 1}
    assert [item["norm_fingerprint"] for item in payload["watchlist"]] == ["norm1", "norm2"]


def test_analyze_document_changes_extracts_amendment_findings():
    text = (
        "MADDE 1- 31/1/2018 tarihli ve 30318 sayılı Resmî Gazete’de yayımlanan "
        "Araçların Satış, Devir ve Tescil Hizmetlerinin Yürütülmesi Hakkında "
        "Yönetmeliğin 31 inci maddesine aşağıdaki fıkra eklenmiştir. "
        "MADDE 2- Aynı Yönetmeliğin 48 inci maddesinin birinci fıkrasının (d) bendinde "
        "yer alan ibaresi değiştirilmiştir."
    )
    item = {
        "doc_id": "resmi_gazete_2026-04-09_20260409_1",
        "issue_date": "2026-04-09",
        "issue_number": "33219",
        "title": "Ornek Degisiklik",
    }

    findings = mod.analyze_document_changes(item, text)

    assert len(findings) == 2
    assert findings[0]["operation"] == "fikra_eklendi"
    assert findings[0]["target_rg_no"] == "30318"
    assert findings[0]["norm_fingerprint"] == "araclarin_satis_devir_ve_tescil_hizmetlerinin_yurutulmesi_hakkinda__30318__31_1_2018"
    assert findings[0]["target_article"] == "31"
    assert findings[0]["target_name"] == "araclarin satis devir ve tescil hizmetlerinin yurutulmesi hakkinda"
    assert findings[1]["operation"] == "ibare_degisti"
    assert findings[1]["target_article"] == "48"
    assert findings[1]["target_paragraph"] == "birinci"
    assert findings[1]["target_bend"] == "d"
    assert findings[1]["target_rg_no"] == "30318"
    assert findings[1]["norm_fingerprint"] == "araclarin_satis_devir_ve_tescil_hizmetlerinin_yurutulmesi_hakkinda__30318__31_1_2018"


def test_build_norm_fingerprint_is_stable_for_same_target_norm():
    first = mod.build_norm_fingerprint(
        target_name="Araçların Satış, Devir ve Tescil Hizmetlerinin Yürütülmesi Hakkında",
        target_rg_no="30318",
        target_rg_date="31/1/2018",
    )
    second = mod.build_norm_fingerprint(
        target_name="Araclarin Satis Devir ve Tescil Hizmetlerinin Yurutulmesi Hakkinda",
        target_rg_no="30318",
        target_rg_date="31 1 2018",
    )

    assert first == second == "araclarin_satis_devir_ve_tescil_hizmetlerinin_yurutulmesi_hakkinda__30318__31_1_2018"


def test_analyze_document_changes_distinguishes_gecici_and_ek_madde_insertions():
    text = (
        "MADDE 1- 5/4/2023 tarihli ve 32154 sayili Resmi Gazete'de yayimlanan "
        "Ornek Yonetmeligin 6 nci maddesi asagidaki sekilde degistirilmistir. "
        "MADDE 2- Ayni Yonetmelige asagidaki gecici madde eklenmistir. "
        "GECICI MADDE 11- (1) Ornek gecis hukmu. "
        "MADDE 3- Ayni Yonetmelige asagidaki ek madde eklenmistir. "
        "EK MADDE 2- (1) Ornek ek hukum."
    )
    item = {
        "doc_id": "resmi_gazete_2026-04-09_20260409_x",
        "issue_date": "2026-04-09",
        "issue_number": "33219",
        "title": "Ornek Gecici Ek Madde",
    }

    findings = mod.analyze_document_changes(item, text)

    assert [finding["operation"] for finding in findings] == [
        "madde_degisti",
        "gecici_madde_eklendi",
        "ek_madde_eklendi",
    ]
    assert findings[0]["target_article"] == "6"
    assert findings[1]["target_article"] == "gecici_11"
    assert findings[2]["target_article"] == "ek_2"
    assert findings[1]["target_rg_no"] == "32154"
    assert findings[2]["target_name"] == "ornek"


def test_analyze_document_changes_distinguishes_bent_and_fikra_changes():
    text = (
        "MADDE 1- 1/1/2020 tarihli ve 31000 sayili Resmi Gazete'de yayimlanan "
        "Ornek Yonetmeligin 10 uncu maddesinin ikinci fikrasi degistirilmistir. "
        "MADDE 2- Ayni Yonetmeligin 12 nci maddesinin birinci fikrasinin (c) bendi degistirilmistir."
    )
    item = {
        "doc_id": "resmi_gazete_2026-04-09_20260409_y",
        "issue_date": "2026-04-09",
        "issue_number": "33219",
        "title": "Ornek Fikra Bent",
    }

    findings = mod.analyze_document_changes(item, text)

    assert [finding["operation"] for finding in findings] == [
        "fikra_degisti",
        "bent_degisti",
    ]
    assert findings[0]["target_article"] == "10"
    assert findings[0]["target_paragraph"] == "ikinci"
    assert findings[1]["target_article"] == "12"
    assert findings[1]["target_paragraph"] == "birinci"
    assert findings[1]["target_bend"] == "c"


def test_analyze_document_changes_extracts_repeal_findings():
    text = "MADDE 5- 6362 sayili Sermaye Piyasasi Kanununun 67 nci maddesi yururlukten kaldirilmistir."
    item = {
        "doc_id": "resmi_gazete_2026-04-09_20260409_99",
        "issue_date": "2026-04-09",
        "issue_number": "33219",
        "title": "Ornek Ilga",
    }

    findings = mod.analyze_document_changes(item, text)

    assert len(findings) == 1
    assert findings[0]["finding_type"] == "repeal"
    assert findings[0]["target_law_no"] == "6362"
    assert findings[0]["target_article"] == "67"


def test_resolve_date_range_supports_days_back():
    args = argparse.Namespace(start_date="", end_date="", days_back=2)
    start_date, end_date = mod.resolve_date_range(args)

    assert (end_date - start_date).days == 2


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=1, dry_run=False, start_date="", end_date="", days_back=0)

    assert mod.is_full_scope_run(args) is False
