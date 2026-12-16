"""Read-only audit of Cloudflare Gateway DNS lists, policy references, and logging privacy."""
from __future__ import annotations

import json
import re
import sys

from cloudflare_api import CloudflareClient
from gateway_config import BLOCKLISTS, GATEWAY_LIST_ID_RE, POLICY_NAME, is_managed_list


def main() -> int:
    client = CloudflareClient.from_env()
    client.ensure_credentials()

    # The shared paginator handles ignored page parameters, overlapping pages,
    # missing pagination metadata, and hard page limits consistently.
    rules = client.get_all("/rules", per_page=100, max_pages=100, delay=0.1)
    lists = client.get_all("/lists", per_page=100, max_pages=100, delay=0.1)
    logging = client.request_json("GET", "/logging", action="reading Gateway logging settings").get("result") or {}

    policy = next((rule for rule in rules if rule.get("name") == POLICY_NAME), None)
    managed = [item for item in lists if is_managed_list(item, POLICY_NAME)]
    managed_ids = {str(item.get("id")) for item in managed if item.get("id")}
    expected_precedence = BLOCKLISTS[0]["priority"]

    policy_refs = set(
        GATEWAY_LIST_ID_RE.findall((policy or {}).get("traffic") or "")
    )
    all_refs = set()
    for rule in rules:
        all_refs.update(GATEWAY_LIST_ID_RE.findall(rule.get("traffic") or ""))

    missing_refs = sorted(policy_refs - {item.get("id") for item in lists})
    unreferenced_managed = sorted(
        item.get("name") for item in managed if item.get("id") not in policy_refs
    )
    used_elsewhere = sorted(
        item.get("name") for item in managed
        if item.get("id") in all_refs and item.get("id") not in policy_refs
    )

    chunk_totals = {}
    for item in managed:
        match = re.search(r"\bChunk\s+\d+/(\d+)\b", item.get("description") or "", re.I)
        if match:
            chunk_totals[match.group(1)] = chunk_totals.get(match.group(1), 0) + 1

    log_settings = logging.get("settings_by_rule_type") or {}
    privacy = {
        "redact_pii": logging.get("redact_pii"),
        "log_all_by_rule_type": {
            kind: (settings or {}).get("log_all")
            for kind, settings in log_settings.items()
        },
        "log_blocks_by_rule_type": {
            kind: (settings or {}).get("log_blocks")
            for kind, settings in log_settings.items()
        },
    }
    privacy_recommendations = []
    if logging.get("redact_pii") is not True:
        privacy_recommendations.append(
            "Consider enabling redact_pii; Cloudflare documents that it redacts source IP, "
            "user email, user ID, device ID, URL, referrer, and user agent from activity logs."
        )
    if any((settings or {}).get("log_all") is True for settings in log_settings.values()):
        privacy_recommendations.append(
            "For a privacy-first setup, consider log_all=false and log_blocks=true "
            "for rule types where retaining blocked-event records is useful."
        )

    issues = []
    if not policy:
        issues.append("Managed Hagezi Pro++ policy is missing.")
    else:
        if policy.get("enabled") is not True:
            issues.append("Managed Hagezi Pro++ policy is disabled.")
        if policy.get("action") != "block" or policy.get("filters") != ["dns"]:
            issues.append("Managed Hagezi Pro++ policy action/filter configuration drifted.")
        if missing_refs:
            issues.append(f"{len(missing_refs)} policy list reference(s) do not exist.")
        if policy.get("precedence") != expected_precedence:
            issues.append(
                f"Managed policy precedence is {policy.get('precedence')!r}; "
                f"expected {expected_precedence!r}."
            )
        if policy_refs != managed_ids:
            issues.append(
                "Managed policy list references do not exactly match the updater-owned list inventory."
            )
        if unreferenced_managed:
            issues.append("One or more updater-owned lists are not referenced by the managed policy.")
    if used_elsewhere:
        issues.append("Some managed lists are also referenced by other policies.")

    report = {
        "read_only": True,
        "policy": {
            "name": POLICY_NAME,
            "found": policy is not None,
            "enabled": (policy or {}).get("enabled"),
            "action": (policy or {}).get("action"),
            "filters": (policy or {}).get("filters"),
            "precedence": (policy or {}).get("precedence"),
            "referenced_list_count": len(policy_refs),
            "missing_references": missing_refs,
        },
        "lists": {
            "account_total": len(lists),
            "managed_count": len(managed),
            "managed_item_count": sum(item.get("count") or 0 for item in managed),
            "unreferenced_managed_lists": unreferenced_managed,
            "managed_lists_used_by_other_policies": used_elsewhere,
            "stale_chunk_denominators": {
                total: count for total, count in chunk_totals.items()
                if int(total) != len(managed)
            },
        },
        "quota": {
            "account_specific_limit_confirmed": False,
            "note": (
                "The audit does not infer a quota from current usage. The updater defaults "
                "to current usage and refuses list growth unless MAX_GATEWAY_LISTS is "
                "explicitly set after the account allowance is verified."
            ),
        },
        "logging_privacy": privacy,
        "privacy_recommendations": privacy_recommendations,
        "issues": issues,
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    client.close()
    return 1 if issues else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"AUDIT FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
