#!/usr/bin/env python3
"""Choose the strongest healthy HaGeZi tier that fits verified Gateway capacity."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import requests

from gateway_config import HAGEZI_TIERS, is_valid_domain


def count_domains(text: str) -> int:
    values = set()
    for raw in text.splitlines():
        value = raw.strip().rstrip(".").lower()
        if value and not value.startswith("#") and is_valid_domain(value):
            values.add(value)
    return len(values)


def additional_lists_required(domain_count: int, max_entries: int, existing_managed_lists: int) -> int:
    """Return only the new lists needed after reusing this tier's owned lists."""
    if domain_count < 0 or max_entries < 1 or existing_managed_lists < 0:
        raise ValueError("Domain count and existing list count must be non-negative; max entries must be positive.")
    total_lists_needed = math.ceil(domain_count / max_entries)
    return max(0, total_lists_needed - existing_managed_lists)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-lists", type=int, required=True)
    parser.add_argument("--max-entries", type=int, required=True)
    parser.add_argument("--current-lists", type=int, required=True)
    parser.add_argument(
        "--existing-lists-report",
        type=Path,
        default=Path("gateway_quota_report.json"),
        help="JSON inventory report containing managed_lists_by_filter.",
    )
    args = parser.parse_args()

    if args.max_lists < 0 or args.max_entries < 1 or args.current_lists < 0:
        parser.error("Capacity values must be non-negative; max-entries must be positive.")

    available_lists = max(0, args.max_lists - args.current_lists)
    managed_counts = {}
    if args.existing_lists_report.is_file():
        with args.existing_lists_report.open(encoding="utf-8") as report_file:
            inventory_report = json.load(report_file)
        managed_counts = inventory_report.get("managed_lists_by_filter") or {}
    session = requests.Session()
    session.headers["User-Agent"] = "Cloudflare-Gateway-Ops/1.0"
    failures = []

    for name, tier in HAGEZI_TIERS.items():
        minimum = tier["minimum_domains"]
        for url in (tier["url"], tier["backup_url1"], tier["backup_url2"], tier["backup_url3"]):
            try:
                response = session.get(url, timeout=35)
                response.raise_for_status()
                count = count_domains(response.text)
                if count < minimum:
                    failures.append(
                        f"{name}: source has only {count:,} valid domains; expected at least {minimum:,}."
                    )
                    continue

                existing_managed = int(managed_counts.get(name, 0))
                new_lists_required = additional_lists_required(
                    count, args.max_entries, existing_managed
                )
                if new_lists_required > available_lists:
                    failures.append(
                        f"{name}: {count:,} domains need {math.ceil(count / args.max_entries)} "
                        f"lists at {args.max_entries:,} entries/list; {existing_managed} "
                        f"owned lists can be reused, leaving {new_lists_required} new lists "
                        f"required, but only {available_lists} account list slots are free."
                    )
                    break

                print(f"selected_filter={name}")
                print(f"selected_domain_count={count}")
                print(f"selected_source={url}")
                print(f"existing_managed_lists={existing_managed}")
                print(f"new_lists_required={new_lists_required}")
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
