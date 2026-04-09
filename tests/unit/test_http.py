"""
Unit tests - http (specter/core/http.py)
Calistir: pytest tests/unit/test_http.py -v
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import requests

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from specter.core.http import build_session, get_thread_session, request_with_retry


class DummyResponse:
    def __init__(self, status_code: int, *, headers: dict[str, str] | None = None, text: str = "") -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            error = requests.HTTPError(f"HTTP {self.status_code}")
            error.response = self
            raise error


class FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class TestBuildSession:
    def test_build_session_applies_headers_and_warmup(self, monkeypatch):
        calls = []

        def fake_get(self, url, **kwargs):
            calls.append((url, kwargs))
            return DummyResponse(200)

        monkeypatch.setattr(requests.Session, "get", fake_get)

        session = build_session(
            headers={"User-Agent": "SpecterTest/1.0"},
            base_url="https://example.test/base",
            warmup=True,
            warmup_timeout=7,
        )

        assert session.headers["User-Agent"] == "SpecterTest/1.0"
        assert session.base_url == "https://example.test/base"  # type: ignore[attr-defined]
        assert calls == [("https://example.test/base", {"timeout": 7})]

    def test_build_session_applies_global_proxy_env(self, monkeypatch):
        monkeypatch.setenv("SPECTER_PROXY_URL", "http://user:pass@proxy.test:9000")

        session = build_session(base_url="https://example.test/base")

        assert session.proxies["http"] == "http://user:pass@proxy.test:9000"
        assert session.proxies["https"] == "http://user:pass@proxy.test:9000"

    def test_build_session_scopes_proxy_by_domain(self, monkeypatch):
        monkeypatch.setenv("SPECTER_PROXY_URL", "http://proxy.test:9000")
        monkeypatch.setenv("SPECTER_PROXY_DOMAINS", "karararama.danistay.gov.tr,emsal.danistay.gov.tr")

        matching = build_session(base_url="https://karararama.danistay.gov.tr")
        non_matching = build_session(base_url="https://www.anayasa.gov.tr")

        assert matching.proxies["https"] == "http://proxy.test:9000"
        assert non_matching.proxies == {}

    def test_build_session_prefers_explicit_proxy_args(self, monkeypatch):
        monkeypatch.setenv("SPECTER_PROXY_URL", "http://proxy.test:9000")

        session = build_session(
            base_url="https://example.test",
            http_proxy="http://explicit-http.test:8000",
            https_proxy="http://explicit-https.test:8443",
            no_proxy="localhost,127.0.0.1",
        )

        assert session.proxies["http"] == "http://explicit-http.test:8000"
        assert session.proxies["https"] == "http://explicit-https.test:8443"
        assert session.proxies["no_proxy"] == "localhost,127.0.0.1"

    def test_get_thread_session_reuses_same_key(self):
        created = []

        def builder():
            created.append(object())
            return created[-1]

        first = get_thread_session("scraper-a", builder=builder)
        second = get_thread_session("scraper-a", builder=builder)
        third = get_thread_session("scraper-b", builder=builder)

        assert first is second
        assert first is not third
        assert len(created) == 2


class TestRequestWithRetry:
    def test_retries_retryable_status_with_backoff(self, monkeypatch):
        sleep_calls = []
        monkeypatch.setattr("specter.core.http.time.sleep", lambda delay: sleep_calls.append(delay))
        monkeypatch.setattr("specter.core.http.random.uniform", lambda start, end: 0.0)

        session = FakeSession([DummyResponse(503), DummyResponse(200)])
        response = request_with_retry(
            session,
            "GET",
            "https://example.test/data",
            max_retries=3,
            backoff_base=2.0,
        )

        assert response.status_code == 200
        assert sleep_calls == [2.0]
        assert session.calls[0][2]["timeout"] == 30

    def test_429_prefers_retry_after_header(self, monkeypatch):
        sleep_calls = []
        monkeypatch.setattr("specter.core.http.time.sleep", lambda delay: sleep_calls.append(delay))
        monkeypatch.setattr("specter.core.http.random.uniform", lambda start, end: 99.0)

        session = FakeSession([DummyResponse(429, headers={"Retry-After": "4"}), DummyResponse(200)])
        response = request_with_retry(session, "GET", "https://example.test/rate")

        assert response.status_code == 200
        assert sleep_calls == [4.0]

    def test_non_retryable_4xx_fast_fails(self):
        session = FakeSession([DummyResponse(404)])

        with pytest.raises(requests.HTTPError):
            request_with_retry(session, "GET", "https://example.test/missing", max_retries=3)

        assert len(session.calls) == 1

    def test_request_exception_retries_and_preserves_timeout(self, monkeypatch):
        sleep_calls = []
        monkeypatch.setattr("specter.core.http.time.sleep", lambda delay: sleep_calls.append(delay))
        monkeypatch.setattr("specter.core.http.random.uniform", lambda start, end: 0.0)

        session = FakeSession(
            [
                requests.Timeout("slow"),
                DummyResponse(200),
            ]
        )
        response = request_with_retry(
            session,
            "POST",
            "https://example.test/submit",
            timeout=12,
            max_retries=2,
            backoff_base=1.5,
        )

        assert response.status_code == 200
        assert sleep_calls == [1.5]
        assert session.calls[0][2]["timeout"] == 12
        assert session.calls[1][2]["timeout"] == 12

    def test_last_retryable_response_is_returned(self, monkeypatch):
        monkeypatch.setattr("specter.core.http.time.sleep", lambda delay: None)
        monkeypatch.setattr("specter.core.http.random.uniform", lambda start, end: 0.0)

        session = FakeSession([DummyResponse(503), DummyResponse(503), DummyResponse(503)])
        response = request_with_retry(session, "GET", "https://example.test/fail", max_retries=3)

        assert response.status_code == 503
        assert len(session.calls) == 3
