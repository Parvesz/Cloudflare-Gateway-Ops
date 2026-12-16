#!/usr/bin/env python3
"""Read Gateway list usage and optionally probe the account's list ceiling.

The default mode is read-only. Active probing is opt-in and bounded: it creates
up to N uniquely named temporary DOMAIN lists, stops on a quota rejection, and
deletes only the temporary lists created by this invocation.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from typing import Any

import requests

from cloudflare_api import CloudflareAPIError, CloudflareClient
from gateway_config import HAGEZI_TIERS, is_managed_list

API_ROOT = "https://api.cloudflare.com/client/v4/accounts"
PER_PAGE = 100
MAX_PAGES = 100
MAX_PROBE_LISTS = 101
REQUEST_TIMEOUT = 30
PUBLISHED_GATEWAY_LIST_DEFAULT = 100

QUOTA_ERROR_RE = re.compile(
    r"(?:maximum|max(?:imum)?|limit|quota).{0,60}\b(?:gateway\s+)?(?:custom\s+)?lists\b|"
    r"\b(?:gateway\s+)?(?:custom\s+)?list\s+(?:count|limit|quota)\b|"
    r"too many (?:gateway\s+)?lists?\b",
    re.IGNORECASE,
)


def is_quota_rejection(errors: list[dict[str, Any]]) -> bool:
    """Only classify explicit quota/limit language as a quota boundary."""
    for item in errors:
        message = str(item.get("message", ""))
        # API throttling is not evidence that the account's list capacity is full.
        if re.search(r"(rate\s+limit|too many requests|requests? per minute)", message, re.I):
            continue
        if QUOTA_ERROR_RE.search(message):
            return True
    return False


def managed_list_counts(inventory: list[dict[str, Any]]) -> dict[str, int]:
    """Count project-owned lists by the shared HaGeZi tier and ownership rules."""
    return {
        tier_key: sum(1 for item in inventory if is_managed_list(item, tier["name"]))
        for tier_key, tier in HAGEZI_TIERS.items()
    }


def validate_probe_count(probe_count: int) -> None:
    """Reject probe sizes outside the explicit safety bound."""
    if not 0 <= probe_count <= MAX_PROBE_LISTS:
        raise ValueError(
            f"--probe-count must be between 0 and {MAX_PROBE_LISTS}."
        )


class GatewayQuotaChecker:
    """List-count quota operations built on the shared Cloudflare client."""

    def __init__(self, account_id: str, api_token: str):
        self.client = CloudflareClient(
            account_id,
            api_token,
            timeout=REQUEST_TIMEOUT,
            max_retries=1,
        )
        self.base_url = f"{self.client.base_url}/lists"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.client.request_json(
            method,
            path,
            params=params,
            json=body,
            action=f"{method.upper()} {path}",
            timeout=REQUEST_TIMEOUT,
            retries=1,
        )

    def get_all_lists(self) -> list[dict[str, Any]]:
        """Read the complete list inventory with shared bounded pagination."""
        return self.client.get_all(
            "/lists",
            per_page=PER_PAGE,
            max_pages=MAX_PAGES,
        )

    def create_probe_list(self, name: str) -> str:
        payload = self.request(
            "POST",
            "/lists",
            body={
                "name": name,
                "type": "DOMAIN",
                "description": (
                    "Temporary list-quota probe. Created by "
                    "Cloudflare-Gateway-Ops; safe to remove."
                ),
            },
        )
        result = payload.get("result") or {}
        list_id = result.get("id")
        if not list_id:
            raise RuntimeError(
                "Cloudflare accepted a probe-list create request but returned "
                "no list ID; inventory reconciliation is required."
            )
        return str(list_id)

    def delete_probe_list(self, list_id: str) -> None:
        self.request("DELETE", f"/lists/{list_id}")

    def probe(self, initial_lists: list[dict[str, Any]], probe_count: int) -> dict[str, Any]:
        initial_count = len(initial_lists)
        initial_ids = {str(item["id"]) for item in initial_lists}
        run_tag = uuid.uuid4().hex[:12]
        probe_names = [
            f"QuotaProbe_{run_tag}_{index:02d}"
            for index in range(1, probe_count + 1)
        ]
        created_ids: set[str] = set()
        created_count = 0
        quota_reached = False
        stop_reason: str | None = None
        ambiguous_write = False
        attempted_names: list[str] = []
        unresolved_probe_names: set[str] = set()

        # Each create is attempted once. A timeout is ambiguous and is never
        # blindly retried because POST is not idempotent.
        try:
            for name in probe_names:
                attempted_names.append(name)
                try:
                    list_id = self.create_probe_list(name)
                    created_ids.add(list_id)
                    created_count += 1
                except CloudflareAPIError as exc:
                    # Reconcile by unique name in case the server committed a
                    # create but the client received an error/ambiguous reply.
                    try:
                        current = self.get_all_lists()
                        created_ids.update(
                            str(item["id"])
                            for item in current
                            if item.get("name") in attempted_names
                        )
                    except Exception as reconcile_exc:
                        unresolved_probe_names.add(name)
                        stop_reason = (
                            f"{exc}; inventory reconciliation failed: {reconcile_exc}"
                        )
                        break
                    if is_quota_rejection(exc.errors):
                        quota_reached = True
                        stop_reason = str(exc)
                    else:
                        stop_reason = str(exc)
                    break
                except requests.RequestException as exc:
                    ambiguous_write = True
                    stop_reason = (
                        "Create request ended ambiguously; it was not retried. "
                        f"Reconciling by unique probe name: {exc}"
                    )
                    try:
                        current = self.get_all_lists()
                        created_ids.update(
                            str(item["id"])
                            for item in current
                            if item.get("name") in attempted_names
                        )
                    except Exception as reconcile_exc:
                        unresolved_probe_names.add(name)
                        stop_reason += f"; inventory reconciliation failed: {reconcile_exc}"
                    break
                except RuntimeError as exc:
                    ambiguous_write = True
                    stop_reason = str(exc)
                    try:
                        current = self.get_all_lists()
                        created_ids.update(
                            str(item["id"])
                            for item in current
                            if item.get("name") in attempted_names
                        )
                    except Exception as reconcile_exc:
                        unresolved_probe_names.update(attempted_names)
                        stop_reason += f"; inventory reconciliation failed: {reconcile_exc}"
                    break
        finally:
            # Only delete resources whose IDs were discovered under this
            # invocation's unguessable run-specific names.
            for list_id in sorted(created_ids):
                try:
                    self.delete_probe_list(list_id)
                except Exception as exc:  # cleanup is best-effort, then verified
                    print(
                        f"WARNING: delete failed for temporary probe {list_id}: {exc}",
                        file=sys.stderr,
                    )

        inventory_error = None
        try:
            remaining = self.get_all_lists()
            remaining_probe_lists = [
                {"id": str(item["id"]), "name": item.get("name")}
                for item in remaining
                if item.get("name") in probe_names
            ]
        except Exception as exc:
            remaining = []
            inventory_error = str(exc)
            unresolved_probe_names.update(attempted_names)
            remaining_probe_lists = [
                {"id": None, "name": name}
                for name in sorted(unresolved_probe_names)
            ]
        cleanup_verified = not remaining_probe_lists and not unresolved_probe_names
        final_non_probe_ids = {
            str(item["id"]) for item in remaining
            if item.get("name") not in probe_names
        }
        inventory_stable = final_non_probe_ids == initial_ids

        inferred_limit = None
        if (
            quota_reached
            and cleanup_verified
            and not ambiguous_write
            and inventory_stable
        ):
            inferred_limit = initial_count + created_count

        if quota_reached:
            outcome = "quota_boundary_observed"
        elif created_count == probe_count and not stop_reason:
            outcome = "at_least"
        else:
            outcome = "inconclusive"

        return {
            "outcome": outcome,
            "initial_list_count": initial_count,
            "successful_probe_creates": created_count,
            "probe_attempts": min(created_count + (1 if stop_reason else 0), probe_count),
            "quota_rejection_observed": quota_reached,
            "inferred_account_limit": inferred_limit,
            "at_least_supported_list_count": (
                initial_count + created_count if not quota_reached else None
            ),
            "cleanup_verified": cleanup_verified,
            "inventory_stable_during_probe": inventory_stable,
            "remaining_probe_lists": remaining_probe_lists,
            "unresolved_probe_names": sorted(unresolved_probe_names),
            "final_inventory_error": inventory_error,
            "ambiguous_create": ambiguous_write,
            "stop_reason": stop_reason,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default="gateway_quota_report.json",
        help="Path for the JSON report (also uploaded by the GitHub Actions workflow).",
    )
    parser.add_argument(
        "--probe-count",
        type=int,
        default=0,
        help=(
            "Opt-in active probe: temporarily create up to 101 empty Gateway "
            "lists, then delete them. Default 0 is read-only."
        ),
    )
    args = parser.parse_args()

    try:
        validate_probe_count(args.probe_count)
    except ValueError as exc:
        parser.error(str(exc))

    report: dict[str, Any] = {
        "status": "starting",
        "read_only": args.probe_count == 0,
        "gateway_lists_in_use": None,
        "managed_lists_by_filter": managed_list_counts([]),
        "published_default_limit": PUBLISHED_GATEWAY_LIST_DEFAULT,
        "published_default_is_account_specific": False,
        "probe_requested": args.probe_count,
        "quota_limit_is_exposed_by_inventory_api": False,
    }
    checker = None
    exit_code = 1
    try:
        account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        if not account_id or not api_token:
            raise RuntimeError("Missing CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN.")

        checker = GatewayQuotaChecker(account_id, api_token)
        inventory = checker.get_all_lists()
        report.update({
            "gateway_lists_in_use": len(inventory),
            "managed_lists_by_filter": managed_list_counts(inventory),
            "note": (
                "Cloudflare's Gateway list inventory does not return an account-specific "
                "maximum. The published default is informational and may differ from "
                "an account's actual entitlement."
            ),
        })

        if args.probe_count:
            report["probe"] = checker.probe(inventory, args.probe_count)
            probe = report["probe"]
            if not probe["cleanup_verified"]:
                report["warning"] = (
                    "Temporary probe-list deletion could not be fully verified. "
                    "Review remaining_probe_lists and unresolved_probe_names."
                )
                exit_code = 2
            elif probe["outcome"] == "inconclusive":
                exit_code = 1
            else:
                exit_code = 0
        else:
            exit_code = 0
        report["status"] = "completed"
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["manual_reconciliation_required"] = args.probe_count > 0
        print(f"QUOTA CHECK FAILED: {exc}", file=sys.stderr)
        exit_code = 1
    finally:
        if checker is not None:
            try:
                checker.client.close()
            except Exception as exc:
                report["client_close_error"] = f"{type(exc).__name__}: {exc}"
                if report.get("status") == "completed":
                    exit_code = 1

    rendered = json.dumps(report, indent=2, sort_keys=True)
    print(rendered)
    try:
        with open(args.output, "w", encoding="utf-8") as report_file:
            report_file.write(rendered + "\n")
    except OSError as exc:
        print(f"Could not write quota report to {args.output}: {exc}", file=sys.stderr)
        exit_code = 1

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        probe = report.get("probe") or {}
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write("## Cloudflare Gateway list quota check\n\n")
            summary.write(f"- Status: **{report.get('status', 'unknown')}**\n")
            summary.write(f"- Current Gateway lists: **{report.get('gateway_lists_in_use', 'unknown')}**\n")
            summary.write(f"- Published default (not account-specific): **{PUBLISHED_GATEWAY_LIST_DEFAULT}**\n")
            if args.probe_count:
                summary.write(f"- Probe outcome: **{probe.get('outcome', 'unknown')}**\n")
                summary.write(f"- Temporary lists created: **{probe.get('successful_probe_creates', 0)}**\n")
                summary.write(f"- Cleanup verified: **{probe.get('cleanup_verified', False)}**\n")
                if probe.get("unresolved_probe_names"):
                    summary.write("- Unresolved temporary names: " + ", ".join(probe["unresolved_probe_names"]) + "\n")
                if probe.get("inferred_account_limit") is not None:
                    summary.write(f"- Inferred account list limit: **{probe['inferred_account_limit']}**\n")
                elif probe.get("at_least_supported_list_count") is not None:
                    summary.write(f"- Proven support: **at least {probe['at_least_supported_list_count']} lists**\n")
            elif report.get("status") == "completed":
                summary.write("- Mode: read-only; no Cloudflare resources were created or changed.\n")
            if report.get("error"):
                summary.write(f"- Error: {report['error']}\n")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
