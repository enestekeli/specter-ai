from __future__ import annotations

from urllib.parse import urlparse


def detect_download_extension(content: bytes, content_type: str, url: str = "") -> str:
    ctype = (content_type or "").lower()
    parsed_url = urlparse(url)
    lower_path = parsed_url.path.lower()

    if content.startswith(b"%PDF") or "pdf" in ctype:
        return ".pdf"
    if "json" in ctype or lower_path.endswith(".json"):
        return ".json"
    if "wordprocessingml" in ctype or lower_path.endswith(".docx"):
        return ".docx"
    if "msword" in ctype or lower_path.endswith(".doc"):
        return ".doc"
    if content.startswith(b"PK\x03\x04"):
        return ".docx"
    if content.startswith(b"\xd0\xcf\x11\xe0"):
        return ".doc"
    if "html" in ctype or content[:200].lstrip().startswith(b"<!doctype html") or b"<html" in content[:500].lower():
        return ".html"
    return ".bin"
