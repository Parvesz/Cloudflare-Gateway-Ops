#!/usr/bin/env python3
"""Choose the strongest healthy HaGeZi tier that fits verified Gateway capacity."""
from __future__ import annotations

import argparse
import math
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
DOMAIN = re.compile(
    r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$",
    re.I,
)


def count_domains(text: str) -> int:
    values = set()
    for raw in text.splitlines():
        value = raw.strip().rstrip(".").lower()
        if value and not value.startswith("#") and DOMAIN.fullmatch(value):
            values.add(value)
    return len(values)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-lists", type=int, required=True)
    parser.add_argument("--max-entries", type=int, required=True)
    parser.add_argument("--current-lists", type=int, required=True)
    args = parser.parse_args()

    if args.max_lists < 0 or args.max_entries < 1 or args.current_lists < 0:
        parser.error("Capacity values must be non-negative; max-entries must be positive.")

    available_lists = max(0, args.max_lists - args.current_lists)
    session = requests.Session()
    session.headers["User-Agent"] = "Cloudflare-Gateway-Ops/1.0"
    failures = []

    for name, slug, minimum in TIERS:
        for template in BASES:
            url = template.format(slug=slug)
            try:
                response = session.get(url, timeout=35)
                response.raise_for_status()
                count = count_domains(response.text)
                if count < minimum:
                    failures.append(
                        f"{name}: source has only {count:,} valid domains; expected at least {minimum:,}."
                    )
                    continue

                required_lists = math.ceil(count / args.max_entries)
                if required_lists > available_lists:
                    failures.append(
                        f"{name}: {count:,} domains need {required_lists} lists at "
                        f"{args.max_entries:,} entries/list, but only {available_lists} "
                        "new list slots are available."
                    )
                    break

                print(f"selected_filter={name}")
                print(f"selected_domain_count={count}")
                print(f"selected_source={url}")
                print(f"required_lists={required_lists}")
                print(f"available_list_slots={available_lists}")
                return 0
            except requests.RequestException as exc:
                failures.append(f"{name} source {url} failed: {exc}")

    print(
        "No HaGeZi tier both passed source validation and fit the verified Gateway capacity.",
        file=sys.stderr,
    )
    for failure in failures:
        print(f"- {failure}", file=sys.stderr)
    print(
        f"- Account capacity: {args.max_lists} total lists, "
        f"{args.current_lists} already in use, {args.max_entries} entries/list.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
