from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sources" / "rekabet"))

import rekabet_kararlari_downloader as rekabet_mod


FIXTURES_DIR = ROOT / "tests" / "fixtures" / "rekabet"
SNAPSHOTS_DIR = ROOT / "tests" / "snapshots"


def load_snapshot(name: str):
    return json.loads((SNAPSHOTS_DIR / name).read_text(encoding="utf-8"))


def test_parse_list_page_matches_snapshot():
    html = (FIXTURES_DIR / "list_page_snapshot.html").read_text(encoding="utf-8")

    assert rekabet_mod.parse_list_page(html) == load_snapshot("rekabet_list_page_sample.json")


def test_parse_total_pages_extracts_last_page():
    html = (FIXTURES_DIR / "list_page_snapshot.html").read_text(encoding="utf-8")
    soup = rekabet_mod.BeautifulSoup(html, "html.parser")

    assert rekabet_mod.parse_total_pages(soup) == 1023


def test_parse_total_pages_supports_data_page_fallback():
    soup = rekabet_mod.BeautifulSoup(
        '<div class="pager"><button data-page="7">7</button><a data-page="11">11</a></div>',
        "html.parser",
    )

    assert rekabet_mod.parse_total_pages(soup) == 11


def test_slugify_normalizes_karar_sayisi():
    assert rekabet_mod.slugify("25-34/810-474") == "25_34_810_474"


def test_tr_date_to_iso_normalizes():
    assert rekabet_mod.tr_date_to_iso("2.4.2026") == "2026-04-02"


def test_build_list_params_includes_filters():
    args = argparse.Namespace(
        search="ilac",
        yayinlanma_tarihi="2.4.2026",
        pdf_text="muafiyet",
        karar_turu="rekabet_ihlali",
        karar_turu_id="",
        karar_sayisi="25-34/810-474",
        karar_tarihi="11.9.2025",
    )

    assert rekabet_mod.build_list_params(args, page=3) == {
        "page": "3",
        "sayfaAdi": "ilac",
        "YayinlanmaTarihi": "2.4.2026",
        "PdfText": "muafiyet",
        "KararTuruID": rekabet_mod.KARAR_TURU_MAP["rekabet_ihlali"],
        "KararSayisi": "25-34/810-474",
        "KararTarihi": "11.9.2025",
    }


def test_is_full_scope_run_false_when_filtered():
    args = argparse.Namespace(
        limit=0,
        dry_run=False,
        search="muafiyet",
        pdf_text="",
        karar_turu="",
        karar_turu_id="",
        karar_sayisi="",
        karar_tarihi="",
        yayinlanma_tarihi="",
    )

    assert rekabet_mod.is_full_scope_run(args) is False


def test_dedupe_items_keeps_first_karar_id():
    items = [
        {"karar_id": "a", "summary": "ilk"},
        {"karar_id": "a", "summary": "ikinci"},
        {"karar_id": "b", "summary": "ucuncu"},
    ]

    assert rekabet_mod.dedupe_items(items) == [
        {"karar_id": "a", "summary": "ilk"},
        {"karar_id": "b", "summary": "ucuncu"},
    ]


def test_download_pdf_duplicate_does_not_leave_artifact(tmp_path, monkeypatch):
    target_stem = "sample"
    registry = rekabet_mod.HashRegistry(tmp_path / "registry.json", save_every=1)
    existing = tmp_path / "existing.pdf"
    existing.write_bytes(b"same-pdf")
    registry.check_and_register(existing, "existing-item", "rekabet", path_hint=str(existing))
    monkeypatch.setattr(rekabet_mod, "OUT_DIR", tmp_path)

    class FakeResponse:
        headers = {"Content-Type": "application/pdf"}
        content = b"same-pdf"

        def raise_for_status(self):
            return None

    monkeypatch.setattr(rekabet_mod, "get_session", lambda: object())
    monkeypatch.setattr(rekabet_mod, "request_with_retry", lambda *args, **kwargs: FakeResponse())

    result = rekabet_mod.download_pdf(
        {"karar_id": "new-item", "pdf_url": "https://example.invalid/file.pdf"},
        target_stem,
        registry,
    )

    assert result["status"] == "duplicate"
    assert result["bytes_written"] == 0
    assert result["duplicate_of_item_id"] == "existing-item"
    assert result["duplicate_of_path"] == str(existing)
    assert not (tmp_path / "sample.pdf").exists()
    assert not (tmp_path / "sample.pdf.download").exists()


def test_download_pdf_detects_json_extension(tmp_path, monkeypatch):
    registry = rekabet_mod.HashRegistry(tmp_path / "registry.json", save_every=1)
    monkeypatch.setattr(rekabet_mod, "OUT_DIR", tmp_path)

    class FakeResponse:
        headers = {"Content-Type": "application/json"}
        content = b'{"ok": true}'

        def raise_for_status(self):
            return None

    monkeypatch.setattr(rekabet_mod, "get_session", lambda: object())
    monkeypatch.setattr(rekabet_mod, "request_with_retry", lambda *args, **kwargs: FakeResponse())

    result = rekabet_mod.download_pdf(
        {"karar_id": "json-item", "pdf_url": "https://example.invalid/file.json"},
        "json_item",
        registry,
    )

    assert result["status"] == "downloaded"
    assert result["saved_extension"] == ".json"
    assert Path(result["saved_path"]).suffix == ".json"


def test_build_page_coverage_uses_item_results():
    entries = rekabet_mod.build_page_coverage(
        page_to_items={
            1: [
                {"karar_id": "a"},
                {"karar_id": "b"},
                {"karar_id": "c"},
            ]
        },
        results=[
            {"status": "downloaded", "item": {"karar_id": "a"}},
            {"status": "duplicate", "item": {"karar_id": "b"}},
            {"status": "error", "item": {"karar_id": "c"}},
        ],
        failed_pages=set(),
    )

    assert len(entries) == 1
    assert entries[0].parsed_count == 3
    assert entries[0].extra["processed_count"] == 3
    assert entries[0].ok == 1
    assert entries[0].duplicate == 1
    assert entries[0].fail == 1
    assert entries[0].has_failures is True


def test_process_item_duplicate_is_deterministically_skipped(tmp_path, monkeypatch):
    checkpoint = rekabet_mod.Checkpoint(tmp_path / "checkpoint.json", save_every=1)
    registry = rekabet_mod.HashRegistry(tmp_path / "registry.json", save_every=1)
    monkeypatch.setattr(rekabet_mod, "OUT_DIR", tmp_path)
    monkeypatch.setattr(rekabet_mod, "PDF_DELAY", 0.0)
    monkeypatch.setattr(rekabet_mod, "download_pdf", lambda *args, **kwargs: {"status": "duplicate", "bytes_written": 0})

    item = {
        "karar_id": "dup-1",
        "karar_sayisi": "25-34/810-474",
        "summary": "test",
    }

    first = rekabet_mod.process_item(item, checkpoint=checkpoint, hash_registry=registry, dry_run=False)
    second = rekabet_mod.process_item(item, checkpoint=checkpoint, hash_registry=registry, dry_run=False)

    assert first["status"] == "duplicate"
    assert second["status"] == "skip"
    meta_payload = json.loads((tmp_path / "metadata" / "meta_dup-1.json").read_text(encoding="utf-8"))
    assert meta_payload["pdf_status"] == "duplicate"
