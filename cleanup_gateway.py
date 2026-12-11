# Cloudflare Gateway Adblock Updater - Cleanup Script
# Removes only this updater's own Hagezi Pro++ policy and recognized lists.

import asyncio
import logging
import os
import sys

from update_gateway import (
    api_request,
    async_delete_lists_batch,
    base_url,
    blocklists,
    check_api_response,
    ensure_credentials,
    get_all_paginated,
    is_managed_list,
    is_managed_policy,
    referenced_list_ids,
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger(__name__)


CLEANUP_CONFIRMATION = "DELETE CLOUDFLARE GATEWAY OPS RESOURCES"


async def main() -> bool:
    ensure_credentials()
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
    try:
        all_policies = get_all_paginated(f"{base_url}/rules")
        all_lists = get_all_paginated(f"{base_url}/lists")
    except Exception as exc:
        logger.error("Failed to fetch initial Gateway state: %s", exc)
        return False

    failures = []
    deleted_total = 0
    for config in blocklists:
        filter_name = config['name']
        policy = next((item for item in all_policies if item.get('name') == filter_name), None)
        logger.info("Processing cleanup for %s", filter_name)

        if policy and not is_managed_policy(policy, filter_name):
            logger.warning(
                "Policy '%s' is not marked as updater-owned. Its lists will not be touched.",
                filter_name
            )
            continue

        if policy:
            try:
                response = api_request('DELETE', f"{base_url}/rules/{policy['id']}")
                check_api_response(response, f"deleting updater-owned policy {filter_name}")
                logger.info("Deleted updater-owned policy %s", filter_name)
            except Exception as exc:
                logger.error("Failed to delete policy %s: %s", filter_name, exc)
                failures.append(f"policy:{filter_name}")
                # Do not delete list data while an active policy may reference it.
                continue

        excluded_policy_ids = {policy.get('id')} if policy else set()
        other_policy_refs = referenced_list_ids(all_policies, excluded_policy_ids)
        matching_owned_lists = [
            item for item in all_lists if is_managed_list(item, filter_name)
        ]
        protected_lists = [
            item for item in matching_owned_lists if item.get('id') in other_policy_refs
        ]
        owned_lists = [
            item for item in matching_owned_lists if item.get('id') not in other_policy_refs
        ]
        for item in protected_lists:
            logger.warning(
                "Keeping list %s because another Gateway policy still references it.",
                item.get('name', item.get('id'))
            )
        if not owned_lists:
            logger.info("No unreferenced updater-owned lists found for %s", filter_name)
            continue

        deleted = await async_delete_lists_batch(owned_lists)
        deleted_total += deleted
        if deleted != len(owned_lists):
            logger.error(
                "Deleted %s of %s unreferenced updater-owned lists for %s",
                deleted, len(owned_lists), filter_name
            )
            failures.append(f"lists:{filter_name}")

    if failures:
        logger.error("Cleanup incomplete: %s", ', '.join(failures))
        return False

    logger.info("Cleanup complete. Deleted %s updater-owned lists.", deleted_total)
    return True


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
