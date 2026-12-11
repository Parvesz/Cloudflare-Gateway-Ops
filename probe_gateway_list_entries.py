#!/usr/bin/env python3
"""Safely probe the maximum number of items accepted in one Gateway list.

Creates one unreferenced temporary DOMAIN list, appends synthetic reserved-domain
values, verifies the remote count, and deletes the list in a finally block.
Never reads or modifies production lists or Gateway policies.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from cloudflare_api import CloudflareClient

API_BASE = "https://api.cloudflare.com/client/v4"
DEFAULT_BATCH_SIZE = 100
MAX_ALLOWED_TARGET = 10000
REPORT_PATH = Path("gateway_entry_capacity_report.json")
LOG = logging.getLogger("gateway-entry-capacity")


class ProbeError(RuntimeError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-entries", type=int, default=2000)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--report", type=Path, default=REPORT_PATH)
    args = parser.parse_args()
    if not 1 <= args.max_entries <= MAX_ALLOWED_TARGET:
        parser.error(f"--max-entries must be between 1 and {MAX_ALLOWED_TARGET}")
    if not 1 <= args.batch_size <= 500:
        parser.error("--batch-size must be between 1 and 500")
    return args


def is_capacity_rejection(errors: Any) -> bool:
    """Only recognize explicit item-count/size limit errors as capacity failures."""
    if not isinstance(errors, list):
        return False
    patterns = (
        r"(?:maximum|max|limit|too many).{0,80}(?:list )?items?",
        r"(?:list )?items?.{0,80}(?:maximum|max|limit|exceed|too many)",
        r"exceed.{0,80}(?:list )?items?",
    )
    for error in errors:
        message = error.get("message", "") if isinstance(error, dict) else str(error)
        normalized = message.lower()
        if any(re.search(pattern, normalized) for pattern in patterns):
            return True
    return False


class GatewayAPI:
    """Entry-capacity operations using the repository-wide Cloudflare client."""

    def __init__(self, account_id: str, token: str) -> None:
        self.client = CloudflareClient(
            account_id,
            token,
            timeout=(15, 60),
            max_retries=1,
        )
        self.base = f"{self.client.base_url}/lists"

    def request(
        self,
        method: str,
        url: str,
        payload: dict | None = None,
        params: dict[str, str] | None = None,
    ) -> dict:
        try:
            response = self.client.request(
                method,
                url,
                json=payload,
                params=params,
                timeout=(15, 60),
                retries=1,
            )
        except requests.RequestException as exc:
            raise ProbeError(f"Network/transport failure ({method}): {exc}") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise ProbeError(
                f"Cloudflare returned non-JSON HTTP {response.status_code}"
            ) from exc
        if not isinstance(body, dict):
            raise ProbeError(
                f"Cloudflare returned an invalid response (HTTP {response.status_code})"
            )
        return {"status": response.status_code, "body": body}

    def create_list(self, name: str, description: str) -> str:
        """Create one temporary DOMAIN list and return its Cloudflare ID."""
        result = self.request(
            "POST",
            self.base,
            payload={"name": name, "type": "DOMAIN", "description": description},
        )
        body = result["body"]
        if result["status"] >= 400 or body.get("success") is not True:
            raise ProbeError(
                f"Cloudflare could not create the temporary list: "
                f"{body.get('errors', body)}"
            )
        list_id = (body.get("result") or {}).get("id")
        if not list_id:
            raise ProbeError(
                "Cloudflare accepted the create request but returned no list ID."
            )
        return str(list_id)

    def find_list_id_by_name(self, name: str) -> str | None:
        """Reconcile a possibly committed create when its response was lost."""
        try:
            lists = self.client.get_all("/lists", per_page=100, max_pages=100)
        except Exception as exc:
            raise ProbeError(
                f"Could not reconcile temporary list {name!r} after creation: {exc}"
            ) from exc

        matches = [item for item in lists if item.get("name") == name]
        if len(matches) > 1:
            ids = [str(item.get("id")) for item in matches]
            raise ProbeError(
                f"Found multiple Gateway lists named {name!r} ({', '.join(ids)}); "
                "refusing ambiguous cleanup."
            )
        if not matches:
            return None

        list_id = matches[0].get("id")
        if not list_id:
            raise ProbeError(
                f"Found temporary list {name!r}, but Cloudflare returned no list ID."
            )
        return str(list_id)

    def append(self, list_id: str, values: list[str]) -> tuple[bool, dict]:
        """Append entries using the Gateway PATCH list endpoint.

        Only an explicit item-capacity error is returned as a normal rejection.
        Permission, validation, throttling, and other API errors fail the probe.
        """
        result = self.request(
            "PATCH",
            f"{self.base}/{list_id}",
            payload={"append": [{"value": value} for value in values]},
        )
        body = result["body"]
        if result["status"] < 400 and body.get("success") is True:
            return True, body
        errors = body.get("errors", [])
        if is_capacity_rejection(errors):
            return False, body
        raise ProbeError(
            "Cloudflare rejected the append for a reason other than a confirmed "
            f"list-item capacity limit (HTTP {result['status']}): "
            f"{errors or body}"
        )

    def delete_list(self, list_id: str) -> bool:
        """Delete the temporary list and require Cloudflare to confirm success."""
        result = self.request("DELETE", f"{self.base}/{list_id}")
        body = result["body"]
        return result["status"] < 400 and body.get("success") is True

    def get_count(self, list_id: str) -> int:
        """Read the total item count without downloading the entire list."""
        result = self.request(
            "GET",
            f"{self.base}/{list_id}/items",
            params={"per_page": "1"},
        )
        body = result["body"]
        if result["status"] != 200 or body.get("success") is not True:
            raise ProbeError(
                f"Could not verify temporary list: {body.get('errors', body)}"
            )
        result_info = body.get("result_info") or {}
        count = result_info.get("total_count")
        if isinstance(count, int) and count >= 0:
            return count
        raise ProbeError(
            "Cloudflare items response did not include result_info.total_count; "
            "refusing to infer the total from a paginated result."
        )


def write_report(path: Path, report: dict) -> None:
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_probe(args: argparse.Namespace) -> int:
    account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not token:
        raise ProbeError("CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN are required.")

    run_id = os.environ.get("GITHUB_RUN_ID", str(uuid.uuid4()))[:24]
    list_name = f"EntryCapacityProbe_{run_id}_{uuid.uuid4().hex[:6]}"
    description = "Temporary entry-capacity probe; not attached to any Gateway policy."
    api = GatewayAPI(account_id, token)
    report: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "list_name": list_name,
        "requested_max_entries": args.max_entries,
        "initial_batch_size": args.batch_size,
        "synthetic_domain_suffix": ".invalid",
        "verified_count": 0,
        "highest_confirmed_count": 0,
        "capacity_reached": False,
        "capacity_rejection": None,
        "cleanup": {
            "attempted": False,
            "success": None,
            "reconciliation_attempted": False,
        },
        "status": "running",
    }
    list_id: str | None = None
    exit_code = 1

    try:
        LOG.info("Creating isolated temporary DOMAIN list: %s", list_name)
        list_id = api.create_list(list_name, description)
        count = api.get_count(list_id)
        if count != 0:
            raise ProbeError(f"New probe list unexpectedly contains {count} items; refusing to continue.")

        batch_size = args.batch_size
        while count < args.max_entries:
            size = min(batch_size, args.max_entries - count)
            values = [
                f"entry-{index:06d}-{run_id.lower()}.capacity-probe.invalid"
                for index in range(count + 1, count + size + 1)
            ]
            accepted, response = api.append(list_id, values)
            if accepted:
                # Read-after-write verification is required; do not trust POST/PATCH alone.
                verified = api.get_count(list_id)
                expected = count + size
                if verified != expected:
                    raise ProbeError(
                        f"Count mismatch after append: expected {expected}, Cloudflare reports {verified}."
                    )
                count = verified
                report["verified_count"] = count
                report["highest_confirmed_count"] = count
                LOG.info("Verified %s entries in the temporary list.", count)
                if count % 1000 == 0 or count == args.max_entries:
                    LOG.info("Milestone reached: %s entries.", count)
                time.sleep(0.25)
                continue

            # A rejected write is a capacity boundary only when Cloudflare's
            # error explicitly identifies the Gateway list-item limit.
            if not is_capacity_rejection(response.get("errors", [])):
                raise ProbeError(
                    "Cloudflare rejected the append without an explicit list-item "
                    f"capacity error: {response.get('errors', response)}"
                )
            if size == 1:
                report["capacity_reached"] = True
                report["capacity_rejection"] = response.get("errors", [])
                LOG.warning("Capacity boundary confirmed at %s entries.", count)
                break
            batch_size = max(1, size // 2)
            LOG.warning(
                "Cloudflare rejected a batch at %s entries; retrying with batch size %s.",
                count, batch_size
            )

        report["status"] = "capacity_reached" if report["capacity_reached"] else "target_verified"
        exit_code = 0
    except Exception as exc:
        report["status"] = "error"
        report["error"] = str(exc)
        LOG.exception("Entry-capacity probe failed; capacity conclusion is unknown.")
    finally:
        if list_id is None:
            # A create request can succeed remotely while its response is lost.
            # Reconcile by this run's unique name before declaring cleanup complete.
            report["cleanup"]["reconciliation_attempted"] = True
            try:
                list_id = api.find_list_id_by_name(list_name)
                if list_id is None:
                    report["cleanup"]["verified_absent"] = True
                    report["cleanup"]["success"] = True
                else:
                    report["cleanup"]["recovered_after_ambiguous_create"] = True
            except Exception as exc:
                report["cleanup"]["success"] = False
                report["cleanup"]["error"] = (
                    f"Could not verify whether the temporary list exists: {exc}"
                )
                LOG.exception(
                    "CLEANUP STATUS UNKNOWN: could not reconcile temporary list %s",
                    list_name,
                )
                exit_code = 1

        if list_id:
            report["list_id"] = str(list_id)
            report["cleanup"]["attempted"] = True
            try:
                report["cleanup"]["success"] = api.delete_list(list_id)
                if report["cleanup"]["success"]:
                    LOG.info("Temporary probe list deleted.")
                else:
                    report["cleanup"]["error"] = "Cloudflare did not confirm list deletion."
                    LOG.error("CLEANUP REQUIRED: temporary list %s (%s)", list_name, list_id)
                    exit_code = 1
            except Exception as exc:
                report["cleanup"]["success"] = False
                report["cleanup"]["error"] = str(exc)
                LOG.exception("CLEANUP REQUIRED: failed to delete temporary list %s (%s)", list_name, list_id)
                exit_code = 1
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        try:
            write_report(args.report, report)
        except OSError:
            LOG.exception("Could not write JSON report.")
            exit_code = 1

    LOG.info("Probe result: %s", json.dumps(report, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        sys.exit(run_probe(parse_args()))
    except ProbeError as exc:
        LOG.error("%s", exc)
        sys.exit(2)
