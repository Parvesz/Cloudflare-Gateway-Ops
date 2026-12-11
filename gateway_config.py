"""Shared Gateway policy, list naming, and identifier configuration."""
from __future__ import annotations

import re

POLICY_NAME = "Hagezi Pro++"
LIST_PREFIX = "Hagezi_Pro++_List_"
GATEWAY_LIST_ID_PATTERN = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
GATEWAY_LIST_ID_RE = re.compile(GATEWAY_LIST_ID_PATTERN)

BLOCKLISTS = [
    {
        "name": "Hagezi Pro++",
        "url": "https://hagezi-mirror.dnsbunker.org/wildcard/pro.plus-onlydomains.txt",
        "backup_url1": "https://raw.githubusercontent.com/hagezi/dns-blocklists/main/wildcard/pro.plus-onlydomains.txt",
        "backup_url2": "https://gitlab.com/hagezi/mirror/-/raw/main/dns-blocklists/wildcard/pro.plus-onlydomains.txt",
        "backup_url3": "https://cdn.jsdelivr.net/gh/hagezi/dns-blocklists@latest/wildcard/pro.plus-onlydomains.txt",
        "priority": 10000,
    }
]
