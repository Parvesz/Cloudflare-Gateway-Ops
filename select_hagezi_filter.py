"""Choose the strongest healthy HaGeZi tier for a first-time setup.

This only checks public blocklist sources. It never contacts Cloudflare and never
downgrades an already-installed policy. Cloudflare credential, API, and quota
failures are deliberately handled separately by the updater.
"""
from __future__ import annotations

import os
import re
import sys
import requests

BASES = [
    "https://hagezi-mirror.dnsbunker.org/wildcard/{slug}-onlydomains.txt",
    "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/{slug}-onlydomains.txt",
    "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/{slug}-onlydomains.txt",
    "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/{slug}-onlydomains.txt",
]
TIERS = [
    ("Pro++", "pro.plus", 200000),
    ("Pro", "pro", 170000),
    ("Normal", "normal", 130000),
    ("Light", "light", 50000),
]
DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.I)


def count_domains(text: str) -> int:
    values = set()
    for raw in text.splitlines():
        value = raw.strip().rstrip(".").lower()
        if not value or value.startswith("#"):
            continue
        if DOMAIN.fullmatch(value):
            values.add(value)
    return len(values)


def main() -> int:
    failures = []
    session = requests.Session()
    session.headers["User-Agent"] = "Cloudflare-Gateway-Ops/1.0"
    for name, slug, minimum in TIERS:
        for template in BASES:
            url = template.format(slug=slug)
            try:
                response = session.get(url, timeout=35)
                response.raise_for_status()
                count = count_domains(response.text)
                if count >= minimum:
                    print(f"selected_filter={name}")
                    print(f"selected_domain_count={count}")
                    print(f"selected_source={url}")
                    print(f"selection_reason=first_available_valid_tier")
                    print(f"::notice title=HaGeZi filter selected::{name} selected with {count:,} valid domains.")
                    return 0
                failures.append(f"{name} at {url}: only {count:,} valid domains (minimum {minimum:,})")
            except requests.RequestException as exc:
                failures.append(f"{name} at {url}: {exc}")
    print("No supported HaGeZi tier passed source validation.", file=sys.stderr)
    for failure in failures:
        print(f"- {failure}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
