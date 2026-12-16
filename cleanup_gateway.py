"""Safely remove only positively identified Cloudflare Gateway Ops resources."""
from __future__ import annotations

import asyncio
import logging
import os
import sys

from cloudflare_api import CloudflareClient
from gateway_config import (
    BLOCKLISTS,
    is_managed_list,
    is_managed_policy,
    referenced_list_ids,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(message)s")
logger = logging.getLogger(__name__)

CLEANUP_CONFIRMATION = "DELETE CLOUDFLARE GATEWAY OPS RESOURCES"


async def main() -> bool:
    """Delete managed resources only after exact confirmation and reference checks."""
    client = CloudflareClient.from_env()
    failures: list[str] = []
    deleted_total = 0
    try:
        client.ensure_credentials()
        supplied_confirmation = os.environ.get("CLEANUP_CONFIRMATION", "")
        if supplied_confirmation != CLEANUP_CONFIRMATION:
            logger.error(
                "Cleanup blocked. Set CLEANUP_CONFIRMATION exactly to: %s",
                CLEANUP_CONFIRMATION,
            )
            return False

        logger.warning(
            "Only updater-owned HaGeZi resources will be removed. "
            "Other Gateway policies and manually-created lists are preserved."
        )
        all_policies = client.get_all("/rules", per_page=100, max_pages=100, delay=0.1)
        all_lists = client.get_all("/lists", per_page=100, max_pages=100, delay=0.1)

        for config in BLOCKLISTS:
            filter_name = config["name"]
            policy = next((item for item in all_policies if item.get("name") == filter_name), None)
            logger.info("Processing cleanup for %s", filter_name)

            if policy and not is_managed_policy(policy, filter_name):
                logger.warning(
                    "Policy '%s' is not marked as updater-owned. Its lists will not be touched.",
                    filter_name,
                )
                continue

            if policy:
                policy_id = str(policy.get("id") or "")
                try:
                    client.request_json(
                        "DELETE", f"/rules/{policy_id}",
                        action=f"deleting updater-owned policy {filter_name}",
                    )
                    refreshed_policies = client.get_all(
                        "/rules", per_page=100, max_pages=100, delay=0.1
                    )
                    if any(str(item.get("id")) == policy_id for item in refreshed_policies):
                        raise RuntimeError("policy remains in the Gateway inventory after DELETE")
                    all_policies = refreshed_policies
                    logger.info("Deleted and verified updater-owned policy %s", filter_name)
                except Exception as exc:
                    logger.error("Failed to delete or verify policy %s: %s", filter_name, exc)
                    failures.append(f"policy:{filter_name}")
                    # Do not delete list data while an active policy may reference it.
                    continue

            excluded_policy_ids = {str(policy.get("id"))} if policy and policy.get("id") else set()
            other_policy_refs = referenced_list_ids(all_policies, excluded_policy_ids)
            matching_owned_lists = [
                item for item in all_lists if is_managed_list(item, filter_name)
            ]
            protected_lists = [
                item for item in matching_owned_lists
                if str(item.get("id")) in other_policy_refs
            ]
            owned_lists = [
                item for item in matching_owned_lists
                if str(item.get("id")) not in other_policy_refs
            ]
            for item in protected_lists:
                logger.warning(
                    "Keeping list %s because another Gateway policy still references it.",
                    item.get("name", item.get("id")),
                )
            if not owned_lists:
                logger.info("No unreferenced updater-owned lists found for %s", filter_name)
                continue

            candidate_ids = {str(item["id"]) for item in owned_lists if item.get("id")}
            for item in owned_lists:
                list_id = str(item.get("id") or "")
                try:
                    client.request_json(
                        "DELETE", f"/lists/{list_id}",
                        action=f"deleting updater-owned list {item.get('name', list_id)}",
                    )
                except Exception as exc:
                    logger.error("Failed to delete list %s: %s", item.get("name", list_id), exc)
                    failures.append(f"list:{list_id}")

            try:
                refreshed_lists = client.get_all(
                    "/lists", per_page=100, max_pages=100, delay=0.1
                )
                remaining_ids = {
                    str(item.get("id")) for item in refreshed_lists
                    if str(item.get("id")) in candidate_ids
                }
                deleted_total += len(candidate_ids - remaining_ids)
                if remaining_ids:
                    logger.error(
                        "Gateway still reports %s cleanup list(s) after DELETE: %s",
                        len(remaining_ids), ", ".join(sorted(remaining_ids)),
                    )
                    failures.append(f"lists:{filter_name}")
                all_lists = refreshed_lists
            except Exception as exc:
                logger.error("Could not verify deletion of lists for %s: %s", filter_name, exc)
                failures.append(f"list-verification:{filter_name}")

        if failures:
            logger.error("Cleanup incomplete: %s", ", ".join(failures))
            return False

        logger.info("Cleanup complete. Deleted and verified %s updater-owned lists.", deleted_total)
        return True
    finally:
        client.close()


if __name__ == "__main__":
    try:
        if not asyncio.run(main()):
            sys.exit(1)
    except KeyboardInterrupt:
        logger.info("Cleanup cancelled by user.")
        sys.exit(130)
    except Exception as exc:
        logger.error("Unexpected cleanup error: %s", exc, exc_info=True)
        sys.exit(1)
