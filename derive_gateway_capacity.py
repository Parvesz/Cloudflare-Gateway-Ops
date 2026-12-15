#!/usr/bin/env python3
"""Derive safe Gateway capacity settings from verified, cleaned-up probes."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

DEFAULT_MAX_GATEWAY_LISTS = 100
DEFAULT_MAX_ENTRIES_PER_GATEWAY_LIST = 1000


def derive_capacity(list_report: dict[str, Any], entry_report: dict[str, Any]) -> dict[str, Any]:
    current = int(list_report.get("gateway_lists_in_use", -1))
    if current < 0:
        raise ValueError("Gateway list inventory did not contain a valid current list count.")

    list_probe = list_report.get("probe") or {}
    if list_probe.get("cleanup_verified") is not True:
        raise ValueError("Gateway list capacity probe cleanup was not verified.")
    if list_probe.get("outcome") == "quota_boundary_observed":
        detected = list_probe.get("inferred_account_limit")
        if not isinstance(detected, int) or detected < current:
            raise ValueError(
                "Cloudflare rejected temporary list creation, but the exact account limit "
                "could not be verified. No capacity value was saved."
            )
        max_lists = detected
        list_limit_exact = True
    elif list_probe.get("outcome") == "at_least":
        proven = list_probe.get("at_least_supported_list_count")
        if not isinstance(proven, int) or proven < current:
            raise ValueError("The list probe did not report a trustworthy proven capacity.")
        max_lists = max(DEFAULT_MAX_GATEWAY_LISTS, proven, current)
        list_limit_exact = False
    else:
        raise ValueError(
            f"Gateway list capacity probe was inconclusive: {list_probe.get('stop_reason') or list_probe.get('outcome')!r}"
        )

    cleanup = entry_report.get("cleanup") or {}
    if cleanup.get("success") is not True:
        raise ValueError("Gateway entry-capacity probe cleanup was not verified.")

    if entry_report.get("status") not in {"capacity_reached", "target_verified"}:
        raise ValueError(
            f"Gateway entry-capacity probe failed: {entry_report.get('error') or entry_report.get('status')!r}"
        )
    max_entries = entry_report.get("highest_confirmed_count")
    if not isinstance(max_entries, int) or max_entries < 1:
        raise ValueError("The entry-capacity probe did not confirm a usable per-list entry count.")

    return {
        "current_gateway_lists": current,
        "max_gateway_lists": max_lists,
        "gateway_list_limit_exact": list_limit_exact,
        "max_entries_per_gateway_list": max_entries,
        "entry_limit_exact": entry_report.get("capacity_reached") is True,
        "list_probe_cleanup_verified": True,
        "entry_probe_cleanup_verified": True,
        "list_capacity_result": "exact" if list_limit_exact else "verified_at_least",
        "entry_capacity_result": (
            "exact" if entry_report.get("capacity_reached") is True else "verified_at_least"
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lists-report", type=Path, default=Path("gateway_quota_report.json"))
    parser.add_argument("--entries-report", type=Path, default=Path("gateway_entry_capacity_report.json"))
    args = parser.parse_args()

    with args.lists_report.open(encoding="utf-8") as source:
        lists = json.load(source)
    with args.entries_report.open(encoding="utf-8") as source:
        entries = json.load(source)

    result = derive_capacity(lists, entries)
    rendered = json.dumps(result, indent=2, sort_keys=True)
    print(rendered)

    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as target:
            target.write(f"max_gateway_lists={result['max_gateway_lists']}\n")
            target.write(f"max_entries_per_gateway_list={result['max_entries_per_gateway_list']}\n")
            target.write(f"current_gateway_lists={result['current_gateway_lists']}\n")
            target.write(f"list_limit_exact={str(result['gateway_list_limit_exact']).lower()}\n")
            target.write(f"entry_limit_exact={str(result['entry_limit_exact']).lower()}\n")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as target:
            target.write("## Detected Cloudflare Gateway capacity\n\n")
            list_label = (
                "account maximum confirmed"
                if result["gateway_list_limit_exact"]
                else "minimum capacity proven (higher custom limits may exist)"
            )
            entry_label = (
                "per-list maximum confirmed"
                if result["entry_limit_exact"]
                else "minimum capacity proven (higher custom limits may exist)"
            )
            target.write(f"- Gateway lists: **{result['max_gateway_lists']:,}** ({list_label})\n")
            target.write(f"- Entries per list: **{result['max_entries_per_gateway_list']:,}** ({entry_label})\n")
            target.write(f"- Lists already in use before probing: **{result['current_gateway_lists']:,}**\n")
            target.write("- Both temporary probe resources were confirmed deleted.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
