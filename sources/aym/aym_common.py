from __future__ import annotations

import re
from pathlib import Path

import requests

from specter.core import (
    build_session as core_build_session,
    get_thread_session as core_get_thread_session,
    request_with_retry as core_request_with_retry,
)


def build_aym_session(*, base_url: str) -> requests.Session:
    return core_build_session(
        base_url=base_url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
            "Referer": base_url,
        },
    )


def get_aym_thread_session(key: str, builder):
    return core_get_thread_session(key, builder=builder)


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    acceptable_statuses: set[int] | None = None,
    max_retries: int = 3,
    retry_delay: float = 5.0,
    jitter_ratio: float = 0.25,
    **kwargs,
) -> requests.Response:
    return core_request_with_retry(
        session,
        method,
        url,
        acceptable_statuses=acceptable_statuses or {200},
        timeout=kwargs.pop("timeout", 30),
        max_retries=max_retries,
        backoff_base=retry_delay,
        jitter_ratio=jitter_ratio,
        **kwargs,
    )


def tr_date_to_iso(date_str: str) -> str:
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", date_str.strip())
    if m:
        return f"{m.group(3)}-{m.group(2).zfill(2)}-{m.group(1).zfill(2)}"
    return date_str.strip()


def build_pdf_urls(year: str, no: str, patterns: list[str]) -> list[str]:
    return [pattern.format(year=year, no=no) for pattern in patterns]


def extract_pdf_url_from_detail(html: str, *, base_url: str) -> str:
    href_match = re.search(r'["\'](?P<href>/Dosyalar/Kararlar/KararPDF/[^"\']+\.pdf)["\']', html, re.IGNORECASE)
    if href_match:
        return base_url + href_match.group("href")
    absolute_match = re.search(r'["\'](?P<href>https?://[^"\']+KararPDF/[^"\']+\.pdf)["\']', html, re.IGNORECASE)
    if absolute_match:
        return absolute_match.group("href")
    return ""
