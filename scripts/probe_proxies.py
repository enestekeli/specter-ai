#!/usr/bin/env python3
from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import urlparse

import requests
import urllib3


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def load_proxies(path: Path) -> list[str]:
    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def normalize_proxy(raw: str, *, default_scheme: str) -> str:
    value = raw.strip()
    if "://" in value:
        return value
    return f"{default_scheme}://{value}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe HTTP proxies against a target URL")
    parser.add_argument("--proxy-file", default="proxies.txt")
    parser.add_argument("--url", default="https://karararama.danistay.gov.tr/?dokumanTuruAdi=DANISTAYKARAR")
    parser.add_argument("--timeout", type=float, default=12.0)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument(
        "--default-scheme",
        default="socks5h",
        choices=["http", "https", "socks5", "socks5h"],
        help="Scheme to prepend when proxy lines do not already include one",
    )
    args = parser.parse_args()

    proxies = [normalize_proxy(item, default_scheme=args.default_scheme) for item in load_proxies(Path(args.proxy_file))]
    if args.limit > 0:
        proxies = proxies[: args.limit]

    print(f"probing {len(proxies)} proxies against {args.url}")
    ok = 0
    for index, proxy in enumerate(proxies, start=1):
        try:
            response = requests.get(
                args.url,
                timeout=args.timeout,
                verify=False,
                proxies={"http": proxy, "https": proxy},
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122"
                    ),
                    "Accept-Language": "tr-TR,tr;q=0.9",
                },
            )
            status = response.status_code
            mark = "OK" if status == 200 else "BAD"
            if status == 200:
                ok += 1
            parsed = urlparse(proxy)
            print(f"[{index}/{len(proxies)}] {mark} {status} {parsed.scheme} {proxy}")
        except Exception as exc:
            message = str(exc)
            if "Missing dependencies for SOCKS support" in message:
                message = f"{message} | install with: pip install pysocks"
            parsed = urlparse(proxy)
            print(f"[{index}/{len(proxies)}] ERR {parsed.scheme or args.default_scheme} {proxy} | {message}")

    print(f"healthy={ok} total={len(proxies)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
