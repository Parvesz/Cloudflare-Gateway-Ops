"""Shared Gateway policy, list naming, ownership, and filter configuration."""
from __future__ import annotations

import os
import re
from typing import Any, Iterable

GATEWAY_LIST_ID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
GATEWAY_LIST_ID_RE = re.compile(GATEWAY_LIST_ID_PATTERN)

MANAGED_BY = "Cloudflare-Gateway-Ops"
LEGACY_MANAGED_BY = "Cloudflare-Gateway-Adblock-Updater"

HAGEZI_TIERS = {
    "Pro++": {
        "name": "Hagezi Pro++", "slug": "pro.plus",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/pro.plus-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro.plus-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/pro.plus-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/pro.plus-onlydomains.txt",
        "minimum_domains": 200000, "priority": 10000,
    },
    "Pro": {
        "name": "Hagezi Pro", "slug": "pro",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/pro-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/pro-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/pro-onlydomains.txt",
        "minimum_domains": 170000, "priority": 10000,
    },
    "Normal": {
        "name": "Hagezi Normal", "slug": "normal",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/normal-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/normal-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/normal-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/normal-onlydomains.txt",
        "minimum_domains": 130000, "priority": 10000,
    },
    "Light": {
        "name": "Hagezi Light", "slug": "light",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/light-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/light-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/light-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/light-onlydomains.txt",
        "minimum_domains": 50000, "priority": 10000,
    },
}


def is_valid_domain(domain: str) -> bool:
    """Validate a DNS hostname with 63-character labels and a 253-character total."""
    if not isinstance(domain, str) or not domain:
        return False
    value = domain[:-1] if domain.endswith(".") else domain
    if not value or len(value) > 253:
        return False
    labels = value.lower().split(".")
    if len(labels) < 2:
        return False
    label_re = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.IGNORECASE)
    return all(label_re.fullmatch(label) is not None for label in labels)


def is_managed_list(item: dict[str, Any], filter_name: str) -> bool:
    """Recognize correctly-prefixed lists with current or legacy ownership markers."""
    prefix = f"{filter_name.replace(' ', '_')}_List_"
    name = str(item.get("name") or "")
    description = str(item.get("description") or "").lower()
    return name.startswith(prefix) and (
        MANAGED_BY.lower() in description
        or LEGACY_MANAGED_BY.lower() in description
        or f"{filter_name} chunk".lower() in description
    )


def is_managed_policy(rule: dict[str, Any], filter_name: str) -> bool:
    """Recognize the exact updater policy and descriptions used by older releases."""
    if rule.get("name") != filter_name:
        return False
    description = str(rule.get("description") or "").lower()
    return (
        MANAGED_BY.lower() in description
        or LEGACY_MANAGED_BY.lower() in description
        or f"block domains from {filter_name}".lower() in description
    )


def referenced_list_ids(
    rules: Iterable[dict[str, Any]],
    excluded_policy_ids: set[str] | None = None,
) -> set[str]:
    """Return list IDs referenced by policies outside the supplied exclusions."""
    excluded = excluded_policy_ids or set()
    referenced: set[str] = set()
    for rule in rules:
        if rule.get("id") in excluded:
            continue
        referenced.update(GATEWAY_LIST_ID_RE.findall(str(rule.get("traffic") or "")))
    return referenced


SELECTED_FILTER = (os.environ.get("HAGEZI_FILTER") or "Pro++").strip()
if SELECTED_FILTER not in HAGEZI_TIERS:
    raise ValueError(
        f"Unsupported HAGEZI_FILTER={SELECTED_FILTER!r}; choose Pro++, Pro, Normal, or Light."
    )
BLOCKLISTS = [HAGEZI_TIERS[SELECTED_FILTER]]
POLICY_NAME = BLOCKLISTS[0]["name"]
LIST_PREFIX = f"{POLICY_NAME.replace(' ', '_')}_List_"
