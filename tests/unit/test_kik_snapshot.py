from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "kik"))

import kik_kurul_kararlari_downloader as kik_mod


LIST_HTML = """
<html><body>
<select name="ctl00$ContentPlaceHolder1$ddlYil">
  <option value="">Seciniz</option>
  <option value="2026">2026</option>
  <option value="2025">2025</option>
</select>
<input type="hidden" name="__VIEWSTATE" value="abc" />
<input type="hidden" name="__EVENTVALIDATION" value="def" />
<table id="grdKurulKararSorguSonuc">
  <tr><th>Baslik</th></tr>
  <tr>
    <td><a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl03$btnOnizle','')"></a></td>
    <td><span>2026/MK-113</span></td>
    <td><span>01.04.2026</span></td>
    <td><span>Ornek Sirket</span></td>
    <td><span>2025/1806668 Ihalesi</span></td>
    <td><span>Gundem 1</span></td>
  </tr>
  <tr>
    <td><a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl04$btnOnizle','')"></a></td>
    <td><span>2026/MK-104</span></td>
    <td><span>31.03.2026</span></td>
    <td><span>Ikinci Sirket</span></td>
    <td><span>2025/539518 Ihalesi</span></td>
    <td><span>Gundem 2</span></td>
  </tr>
  <tr>
    <td colspan="6">
      <div class="sayfalama">
        <div class="gridPageButtons">
          <span class="active">1</span>
          <a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl04','')">2</a>
          <a href="javascript:__doPostBack('ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl05','')">&gt;</a>
        </div>
        <div class="gridToplamSayi"><b>Toplam Kayıt Sayısı:</b>15 </div>
      </div>
    </td>
  </tr>
</table>
</body></html>
"""


def test_parse_year_options_extracts_descending_values():
    assert kik_mod.parse_year_options(LIST_HTML) == ["2026", "2025"]


def test_extract_state_fields_pulls_hidden_inputs():
    fields = kik_mod.extract_state_fields(LIST_HTML)

    assert fields["__VIEWSTATE"] == "abc"
    assert fields["__EVENTVALIDATION"] == "def"


def test_parse_list_page_extracts_rows_and_pager():
    parsed = kik_mod.parse_list_page(LIST_HTML, year="2026", page_number=1)

    assert parsed.total_count == 15
    assert parsed.total_pages == 8
    assert parsed.pager_targets[2] == "ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl04"
    assert parsed.next_target == "ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl14$ctl05"
    assert parsed.items[0]["doc_id"] == "2026_mk_113"
    assert parsed.items[0]["karar_tarihi_iso"] == "2026-04-01"
    assert parsed.items[0]["detail_event_target"] == "ctl00$ContentPlaceHolder1$grdKurulKararSorguSonuc$ctl03$btnOnizle"


def test_build_year_search_fields_sets_expected_defaults():
    fields = kik_mod.build_year_search_fields({"__VIEWSTATE": "abc"}, year="2026")

    assert fields["ctl00$ContentPlaceHolder1$ddlYil"] == "2026"
    assert fields["ctl00$ContentPlaceHolder1$kurulKararTip"] == "rbUyusmazlik"
    assert fields["__EVENTTARGET"] == "ctl00$ContentPlaceHolder1$btnAra"


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=5, dry_run=False, year="")

    assert kik_mod.is_full_scope_run(args) is False


def test_build_item_artifact_contains_key_fields():
    item = kik_mod.parse_list_page(LIST_HTML, year="2026", page_number=1).items[0]
    html = kik_mod.build_item_artifact(item).decode("utf-8")

    assert "2026/MK-113" in html
    assert "Ornek Sirket" in html
    assert "2025/1806668 Ihalesi" in html
