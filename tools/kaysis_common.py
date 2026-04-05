from __future__ import annotations

import json
import random
import time
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter


MessageFn = Callable[[str], None]


def build_session(
    *,
    base_url: str,
    headers: dict[str, str],
    warmup: bool = True,
    warmup_timeout: int = 15,
    pool_connections: int | None = None,
    pool_maxsize: int | None = None,
    on_warmup_error: Callable[[Exception], None] | None = None,
) -> requests.Session:
    session = requests.Session()
    session.headers.update(headers)

    if pool_connections is not None or pool_maxsize is not None:
        adapter = HTTPAdapter(
            pool_connections=pool_connections or 10,
            pool_maxsize=pool_maxsize or 10,
        )
        session.mount("https://", adapter)
        session.mount("http://", adapter)

    if warmup:
        try:
            session.get(base_url + "/", timeout=warmup_timeout)
        except Exception as exc:
            if on_warmup_error:
                on_warmup_error(exc)

    return session


def safe_request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    retries: int = 3,
    delay_min: float = 0.0,
    delay_max: float = 0.0,
    timeout: int = 20,
    stream: bool = False,
    data: dict[str, Any] | str | None = None,
    headers: dict[str, str] | None = None,
    retry_other_statuses: bool = False,
    return_none_statuses: tuple[int, ...] = (404,),
    rate_limit_statuses: tuple[int, ...] = (429,),
    rate_limit_wait_base: int = 10,
    retry_wait_base: int = 5,
    on_rate_limit: MessageFn | None = None,
    on_http_error: MessageFn | None = None,
    on_request_error: MessageFn | None = None,
    on_final_error: MessageFn | None = None,
) -> requests.Response | None:
    for attempt in range(1, retries + 1):
        try:
            if delay_min or delay_max:
                time.sleep(random.uniform(delay_min, delay_max))

            response = session.request(
                method=method,
                url=url,
                timeout=timeout,
                stream=stream,
                data=data,
                headers=headers,
            )

            if response.status_code == 200:
                return response

            if response.status_code in rate_limit_statuses:
                wait = rate_limit_wait_base * attempt
                if on_rate_limit:
                    on_rate_limit(f"{wait}s bekleniyor ({url})")
                time.sleep(wait)
                continue

            if response.status_code in return_none_statuses:
                return None

            if on_http_error:
                on_http_error(
                    f"HTTP {response.status_code}: {url} (deneme {attempt}/{retries})"
                )

            if not retry_other_statuses:
                return None

            time.sleep(retry_wait_base * attempt)

        except requests.RequestException as exc:
            if on_request_error:
                on_request_error(f"{exc} (deneme {attempt}/{retries})")
            time.sleep(retry_wait_base * attempt)

    if on_final_error:
        on_final_error(url)
    return None


def safe_get(
    session: requests.Session,
    url: str,
    *,
    retries: int = 3,
    delay_min: float = 0.0,
    delay_max: float = 0.0,
    timeout: int = 20,
    stream: bool = False,
    retry_other_statuses: bool = False,
    return_none_statuses: tuple[int, ...] = (404,),
    rate_limit_statuses: tuple[int, ...] = (429,),
    rate_limit_wait_base: int = 10,
    retry_wait_base: int = 5,
    on_rate_limit: MessageFn | None = None,
    on_http_error: MessageFn | None = None,
    on_request_error: MessageFn | None = None,
    on_final_error: MessageFn | None = None,
) -> requests.Response | None:
    return safe_request(
        session,
        "GET",
        url,
        retries=retries,
        delay_min=delay_min,
        delay_max=delay_max,
        timeout=timeout,
        stream=stream,
        retry_other_statuses=retry_other_statuses,
        return_none_statuses=return_none_statuses,
        rate_limit_statuses=rate_limit_statuses,
        rate_limit_wait_base=rate_limit_wait_base,
        retry_wait_base=retry_wait_base,
        on_rate_limit=on_rate_limit,
        on_http_error=on_http_error,
        on_request_error=on_request_error,
        on_final_error=on_final_error,
    )


def safe_post(
    session: requests.Session,
    url: str,
    data: dict[str, Any] | str,
    *,
    retries: int = 3,
    delay_min: float = 0.0,
    delay_max: float = 0.0,
    timeout: int = 20,
    headers: dict[str, str] | None = None,
    retry_other_statuses: bool = False,
    return_none_statuses: tuple[int, ...] = (),
    rate_limit_statuses: tuple[int, ...] = (429,),
    rate_limit_wait_base: int = 10,
    retry_wait_base: int = 5,
    on_rate_limit: MessageFn | None = None,
    on_http_error: MessageFn | None = None,
    on_request_error: MessageFn | None = None,
    on_final_error: MessageFn | None = None,
) -> requests.Response | None:
    return safe_request(
        session,
        "POST",
        url,
        retries=retries,
        delay_min=delay_min,
        delay_max=delay_max,
        timeout=timeout,
        data=data,
        headers=headers,
        retry_other_statuses=retry_other_statuses,
        return_none_statuses=return_none_statuses,
        rate_limit_statuses=rate_limit_statuses,
        rate_limit_wait_base=rate_limit_wait_base,
        retry_wait_base=retry_wait_base,
        on_rate_limit=on_rate_limit,
        on_http_error=on_http_error,
        on_request_error=on_request_error,
        on_final_error=on_final_error,
    )


def load_json(path: str | Path, default: Any) -> Any:
    file_path = Path(path)
    if file_path.exists():
        with open(file_path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    return default


def save_json(
    path: str | Path,
    data: Any,
    *,
    indent: int = 2,
    on_save: MessageFn | None = None,
) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=indent)
    if on_save:
        on_save(str(file_path))
