"""Shared Gateway policy, list naming, and identifier configuration."""
from __future__ import annotations

import os
import re

POLICY_NAME = "Hagezi Pro++"
LIST_PREFIX = "Hagezi_Pro++_List_"
GATEWAY_LIST_ID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
GATEWAY_LIST_ID_RE = re.compile(GATEWAY_LIST_ID_PATTERN)

# Only the standard HaGeZi DNS wildcard-domains format is supported here.
# The setup workflow selects the strongest feed that passes source validation.
_FILTERS = {
    "Pro++": {
        "name": "Hagezi Pro++",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/pro.plus-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro.plus-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/pro.plus-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/pro.plus-onlydomains.txt",
        "minimum_domains": 200000,
        "minimum_domains": 200000,
        "minimum_domains": 170000,
        "minimum_domains": 130000,
        "minimum_domains": 50000,
        "priority": 10000,
    },
    "Pro": {
        "name": "Hagezi Pro",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/pro-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/pro-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/pro-onlydomains.txt",
        "minimum_domains": 170000,
        "priority": 10000,
    },
    "Normal": {
        "name": "Hagezi Normal",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/normal-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/normal-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/normal-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/normal-onlydomains.txt",
        "minimum_domains": 130000,
        "priority": 10000,
    },
    "Light": {
        "name": "Hagezi Light",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/light-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/light-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/light-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/light-onlydomains.txt",
        "minimum_domains": 50000,
        "priority": 10000,
    },
}

SELECTED_FILTER = os.environ.get("HAGEZI_FILTER", "Pro++").strip()
if SELECTED_FILTER not in _FILTERS:
    raise ValueError(
        f"Unsupported HAGEZI_FILTER={SELECTED_FILTER!r}; choose Pro++, Pro, Normal, or Light."
    )

BLOCKLISTS = [_FILTERS[SELECTED_FILTER]]
POLICY_NAME = BLOCKLISTS[0]["name"]
LIST_PREFIX = f"{POLICY_NAME.replace(' ', '_')}_List_"
