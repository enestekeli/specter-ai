from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from specter.core import detect_download_extension


def test_detect_download_extension_pdf_by_magic_bytes():
    assert detect_download_extension(b"%PDF-1.7 sample", "application/octet-stream") == ".pdf"


def test_detect_download_extension_doc_by_content_type():
    assert detect_download_extension(b"doc-bytes", "application/msword") == ".doc"


def test_detect_download_extension_json_by_content_type():
    assert detect_download_extension(b'{"ok": true}', "application/json") == ".json"


def test_detect_download_extension_docx_by_zip_signature():
    assert detect_download_extension(b"PK\x03\x04docx", "application/octet-stream") == ".docx"
