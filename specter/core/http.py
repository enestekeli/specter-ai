from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable

import requests
from requests.adapters import HTTPAdapter

DEFAULT_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_thread_local = threading.local()


def build_session(
    *,
    headers: dict[str, str] | None = None,
    base_url: str | None = None,
    warmup: bool = False,
    warmup_timeout: int = 15,
    pool_connections: int = 10,
    pool_maxsize: int = 20,
) -> requests.Session:
    session = requests.Session()
    adapter = HTTPAdapter(pool_connections=pool_connections, pool_maxsize=pool_maxsize)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    if headers:
        session.headers.update(headers)
    if base_url:
        session.base_url = base_url  # type: ignore[attr-defined]
    if warmup and base_url:
        session.get(base_url, timeout=warmup_timeout)
    return session


def get_thread_session(key: str, *, builder: Callable[[], requests.Session]) -> requests.Session:
    sessions = getattr(_thread_local, "sessions", None)
    if sessions is None:
        sessions = {}
        _thread_local.sessions = sessions
    session = sessions.get(key)
    if session is None:
        session = builder()
        sessions[key] = session
    return session


def _parse_retry_after(retry_after: str | None) -> float | None:
    if not retry_after:
        return None
    try:
        return max(float(retry_after), 0.0)
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(retry_after)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    delta = (parsed - datetime.now(timezone.utc)).total_seconds()
    return max(delta, 0.0)


def _compute_backoff(attempt: int, *, backoff_base: float, jitter_ratio: float, retry_after: str | None = None) -> float:
    retry_after_delay = _parse_retry_after(retry_after)
    if retry_after_delay is not None:
        return retry_after_delay
    base_delay = backoff_base * (2 ** (attempt - 1))
    jitter = random.uniform(0.0, base_delay * max(jitter_ratio, 0.0))
    return base_delay + jitter


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: int | float = 30,
    max_retries: int = 3,
    backoff_base: float = 1.0,
    jitter_ratio: float = 0.25,
    retry_statuses: set[int] | frozenset[int] | None = None,
    acceptable_statuses: set[int] | frozenset[int] | None = None,
    retry_message: str | None = None,
    **kwargs,
) -> requests.Response:
    retry_statuses = retry_statuses or DEFAULT_RETRY_STATUSES
    acceptable_statuses = acceptable_statuses or {200}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        request_kwargs = dict(kwargs)
        request_kwargs["timeout"] = timeout
        try:
            response = session.request(method=method, url=url, **request_kwargs)
            if response.status_code in acceptable_statuses:
                return response
            if response.status_code in retry_statuses:
                if attempt >= max_retries:
                    return response
                delay = _compute_backoff(
                    attempt,
                    backoff_base=backoff_base,
                    jitter_ratio=jitter_ratio,
                    retry_after=response.headers.get("Retry-After"),
                )
                if retry_message:
                    print(
                        f"[RETRY {attempt}/{max_retries - 1}] {retry_message}"
                        f" | status={response.status_code} | bekleme={delay:.1f}s"
                    )
                time.sleep(delay)
                continue
            response.raise_for_status()
            return response
        except requests.RequestException as exc:
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code is not None and status_code not in retry_statuses:
                raise
            if attempt >= max_retries:
                raise
            delay = _compute_backoff(
                attempt,
                backoff_base=backoff_base,
                jitter_ratio=jitter_ratio,
            )
            if retry_message:
                print(
                    f"[RETRY {attempt}/{max_retries - 1}] {retry_message}"
                    f" | status={status_code or 'n/a'} | bekleme={delay:.1f}s"
                )
            time.sleep(delay)
            last_exc = exc
    if last_exc is not None:
        raise last_exc
    raise RuntimeError("request_with_retry exhausted without response or exception")
