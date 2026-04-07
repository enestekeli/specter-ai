from __future__ import annotations

import argparse
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "kvkk"))

import kvkk_karar_ozetleri_downloader as kvkk_mod


LIST_HTML = """
<html><body>
<div class="news__item">
  <h2>Birinci Karar Basligi</h2>
  <a href="/Icerik/8140/2024-1385">Devamını Gör</a>
</div>
<div class="news__item">
  <h2>Ikinci Karar Basligi</h2>
  <a href="https://www.kvkk.gov.tr/Icerik/8141/2024-1176">Devamını Gör</a>
</div>
<div class="pager">
  <a href="/Icerik/5406/kurul-karar-ozetleri?page=1">1</a>
  <a href="/Icerik/5406/kurul-karar-ozetleri?page=7">7</a>
</div>
</body></html>
"""


DETAIL_HTML = """
<div class="news__detail-article">
  <h2>Ornek Karar Basligi</h2>
  <div style="text-align:justify;">
    <table>
      <tr><td><strong>Karar Tarihi</strong></td><td>:</td><td>08/08/2024</td></tr>
      <tr><td><strong>Karar No</strong></td><td>:</td><td>2024/1385</td></tr>
      <tr><td><strong>Konu Özeti</strong></td><td>:</td><td>Ornek konu</td></tr>
    </table>
    <p>Ilk paragraf.</p>
    <ul><li>Birinci madde</li><li>Ikinci madde</li></ul>
    <a href="/SharedFolderServer/CMSFiles/test.pdf">PDF</a>
  </div>
</div>
"""


def test_parse_list_page_extracts_titles_and_urls():
    assert kvkk_mod.parse_list_page(LIST_HTML) == [
        {
            "content_id": "8140",
            "title": "Birinci Karar Basligi",
            "detail_url": "https://www.kvkk.gov.tr/Icerik/8140/2024-1385",
            "source_url": "https://www.kvkk.gov.tr/Icerik/8140/2024-1385",
            "summary": "Birinci Karar Basligi",
        },
        {
            "content_id": "8141",
            "title": "Ikinci Karar Basligi",
            "detail_url": "https://www.kvkk.gov.tr/Icerik/8141/2024-1176",
            "source_url": "https://www.kvkk.gov.tr/Icerik/8141/2024-1176",
            "summary": "Ikinci Karar Basligi",
        },
    ]


def test_parse_total_pages_extracts_last_page():
    soup = kvkk_mod.BeautifulSoup(LIST_HTML, "html.parser")

    assert kvkk_mod.parse_total_pages(soup) == 7


def test_parse_detail_page_extracts_fields_and_pdf_url():
    parsed = kvkk_mod.parse_detail_page(DETAIL_HTML, detail_url="https://www.kvkk.gov.tr/Icerik/8140/2024-1385")

    assert parsed["content_id"] == "8140"
    assert parsed["title"] == "Ornek Karar Basligi"
    assert parsed["karar_tarihi"] == "08/08/2024"
    assert parsed["karar_tarihi_iso"] == "2024-08-08"
    assert parsed["karar_no"] == "2024/1385"
    assert parsed["konu_ozeti"] == "Ornek konu"
    assert parsed["pdf_url"] == "https://www.kvkk.gov.tr/SharedFolderServer/CMSFiles/test.pdf"
    assert "Ilk paragraf." in parsed["body_text"]
    assert "Birinci madde" in parsed["body_text"]


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(limit=5, dry_run=False)

    assert kvkk_mod.is_full_scope_run(args) is False


def test_download_resource_detects_html_extension(tmp_path, monkeypatch):
    registry = kvkk_mod.HashRegistry(tmp_path / "registry.json", save_every=1)
    monkeypatch.setattr(kvkk_mod, "OUT_DIR", tmp_path)

    class FakeResponse:
        headers = {"Content-Type": "text/html; charset=utf-8"}
        content = b"<html><body>ok</body></html>"

        def raise_for_status(self):
            return None

    monkeypatch.setattr(kvkk_mod, "get_session", lambda: object())
    monkeypatch.setattr(kvkk_mod, "request_with_retry", lambda *args, **kwargs: FakeResponse())

    result = kvkk_mod.download_resource(
        {"content_id": "8140", "detail_url": "https://www.kvkk.gov.tr/Icerik/8140/2024-1385", "pdf_url": ""},
        "sample",
        registry,
    )

    assert result["status"] == "downloaded"
    assert result["saved_extension"] == ".html"
    assert Path(result["saved_path"]).suffix == ".html"
