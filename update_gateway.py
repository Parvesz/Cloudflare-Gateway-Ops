# Cloudflare Gateway Adblock Updater
# Author: SeriousHoax
# GitHub: https://github.com/SeriousHoax
# License: MIT

import atexit
import requests
import aiohttp
import asyncio
import json
import os
import sys
import time
import logging
import re
import math
from typing import Dict, List, Optional
from datetime import datetime

from gateway_config import (
    BLOCKLISTS,
    GATEWAY_LIST_ID_RE,
    LEGACY_MANAGED_BY,
    MANAGED_BY,
    is_managed_list,
    is_managed_policy,
    is_valid_domain,
    referenced_list_ids,
)

from cloudflare_api import (
    CloudflareClient,
    async_api_request as shared_async_api_request,
    bounded_retry_delay as shared_bounded_retry_delay,
    paginate_collection,
    parse_response,
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(message)s')
logger = logging.getLogger(__name__)

# Get env vars from GitHub secrets
api_token = os.environ.get('CLOUDFLARE_API_TOKEN', '')
account_id = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '')

def ensure_credentials() -> None:
    """Validate credentials at execution time so utility functions can be tested."""
    if not api_token or not account_id:
        raise RuntimeError("Missing CLOUDFLARE_API_TOKEN or CLOUDFLARE_ACCOUNT_ID.")

def _env_int(name: str, default: int, minimum: Optional[int] = None) -> int:
    """Parse an integer environment setting with an actionable error."""
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer; received {raw!r}.") from exc
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}; received {value}.")
    return value


def _env_float(name: str, default: float, minimum: Optional[float] = None,
               maximum: Optional[float] = None) -> float:
    """Parse a floating-point environment setting with range validation."""
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number; received {raw!r}.") from exc
    if not math.isfinite(value):
        raise ValueError(f"{name} must be a finite number; received {raw!r}.")
    if minimum is not None and value < minimum:
        raise ValueError(f"{name} must be at least {minimum}; received {value}.")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}; received {value}.")
    return value


def _env_bool(name: str, default: bool) -> bool:
    """Accept only explicit true/false values for boolean environment settings."""
    raw = os.environ.get(name, str(default)).strip().lower()
    if raw not in {"true", "false"}:
        raise ValueError(f"{name} must be 'true' or 'false'; received {raw!r}.")
    return raw == "true"


# Configuration
REQUEST_TIMEOUT = _env_int("REQUEST_TIMEOUT", 30, minimum=1)
MAX_RETRIES = _env_int("MAX_RETRIES", 3, minimum=1)
WRITE_RATE_LIMIT_RETRIES = _env_int("WRITE_RATE_LIMIT_RETRIES", 6, minimum=1)
GATEWAY_WRITE_MIN_INTERVAL_SECONDS = _env_float(
    "GATEWAY_WRITE_MIN_INTERVAL_SECONDS", 1.0, minimum=0
)
BACKOFF_FACTOR = 5
MAX_RETRY_DELAY_SECONDS = _env_int("MAX_RETRY_DELAY_SECONDS", 60, minimum=0)
CHUNK_SIZE = _env_int("MAX_ENTRIES_PER_GATEWAY_LIST", 1000, minimum=1)
MAX_GATEWAY_LISTS = _env_int("MAX_GATEWAY_LISTS", 100, minimum=0)  # First-run safety default; setup replaces with account capacity
MAX_LISTS_WARNING = _env_int("MAX_LISTS_WARNING", 270, minimum=0)
MIN_DOMAIN_COUNT = _env_int(
    "MIN_DOMAIN_COUNT",
    BLOCKLISTS[0].get("minimum_domains", 100000),
    minimum=0,
)
MAX_DOMAIN_SHRINK_PERCENT = _env_float(
    "MAX_DOMAIN_SHRINK_PERCENT", 50, minimum=0, maximum=100
)
ALLOW_LARGE_SHRINK = _env_bool("ALLOW_LARGE_SHRINK", False)
API_DELAY = _env_float("API_DELAY_SECONDS", 0.5, minimum=0)

# Async configuration
MAX_CONCURRENT_REQUESTS = _env_int("MAX_CONCURRENT_REQUESTS", 5, minimum=1)
MAX_PAGINATION_PAGES = _env_int("MAX_PAGINATION_PAGES", 100, minimum=1)

# Version tracking configuration
Fresh_Start = _env_bool("FRESH_START", False)
CHECK_VERSIONS = _env_bool("CHECK_VERSIONS", True)
DRY_RUN = _env_bool("DRY_RUN", False)
# Used only by the guided one-click setup workflow. Clicking that workflow
# explicitly authorizes applying the update after its internal dry-run passes.
AUTO_APPLY_AFTER_DRY_RUN = _env_bool("AUTO_APPLY_AFTER_DRY_RUN", False)
DRY_RUN_REPORT_PATH = "gateway_dry_run_report.json"
READ_ONLY_METHODS = {"GET", "HEAD", "OPTIONS"}


def assert_write_allowed(method: str) -> None:
    """Block every Cloudflare mutation while DRY_RUN is enabled."""
    verb = method.upper()
    if DRY_RUN and verb not in READ_ONLY_METHODS:
        raise RuntimeError(
            f"Cloudflare {verb} request blocked by DRY_RUN; no production changes are allowed."
        )


def write_dry_run_report(report: Dict) -> None:
    """Write a local preview report. This does not call the Cloudflare API."""
    if not DRY_RUN:
        raise RuntimeError("A dry-run report can only be written when DRY_RUN=true.")
    with open(DRY_RUN_REPORT_PATH, "w", encoding="utf-8") as report_file:
        json.dump(report, report_file, indent=2, sort_keys=True)
        report_file.write("\n")
    logger.info("📝 Dry-run report written to %s", DRY_RUN_REPORT_PATH)


def bounded_retry_delay(retry_after: Optional[str], fallback: int) -> int:
    """Shared bounded Retry-After parser, retaining the updater's public helper."""
    return shared_bounded_retry_delay(retry_after, fallback, MAX_RETRY_DELAY_SECONDS)

# API base URL
base_url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/gateway"

headers = {
    "Authorization": f"Bearer {api_token}",
    "Content-Type": "application/json"
}

# One aiohttp session and event loop for all async phases of this updater run.
# The synchronous orchestrator performs work between async phases; a new
# _run_async() per phase would otherwise discard keep-alive connections.
# External async callers still receive their own session.
_ASYNC_RUNTIME = None


class _AsyncGatewayRuntime:
    def __init__(self):
        self.loop = asyncio.new_event_loop()

        async def create_session():
            return aiohttp.ClientSession(headers=headers)

        self.session = self.loop.run_until_complete(create_session())

    def run(self, awaitable):
        return self.loop.run_until_complete(awaitable)

    def close(self):
        if not self.loop.is_closed():
            if not self.session.closed:
                self.loop.run_until_complete(self.session.close())
            self.loop.close()


class _SharedClientSessionContext:
    def __init__(self, request_headers):
        self.request_headers = request_headers
        self.owned_session = None

    async def __aenter__(self):
        runtime = _ASYNC_RUNTIME
        running_loop = asyncio.get_running_loop()
        if runtime is not None and runtime.loop is running_loop:
            return runtime.session
        self.owned_session = aiohttp.ClientSession(headers=self.request_headers)
        return self.owned_session

    async def __aexit__(self, exc_type, exc_value, traceback):
        if self.owned_session is not None:
            await self.owned_session.close()
        return False


def shared_client_session(headers=None):
    """Borrow the updater-run session, or own a temporary one for external loops."""
    return _SharedClientSessionContext(headers or {})


def _run_async(awaitable):
    """Run one async phase on the updater's persistent loop and shared session."""
    global _ASYNC_RUNTIME
    if _ASYNC_RUNTIME is None or _ASYNC_RUNTIME.loop.is_closed():
        _ASYNC_RUNTIME = _AsyncGatewayRuntime()
    return _ASYNC_RUNTIME.run(awaitable)


def close_async_runtime():
    """Close the persistent aiohttp session and its event loop."""
    global _ASYNC_RUNTIME
    runtime, _ASYNC_RUNTIME = _ASYNC_RUNTIME, None
    if runtime is not None:
        runtime.close()


atexit.register(close_async_runtime)


cloudflare_client = CloudflareClient(
    account_id,
    api_token,
    timeout=REQUEST_TIMEOUT,
    max_retries=MAX_RETRIES,
    backoff_factor=BACKOFF_FACTOR,
    max_retry_delay=MAX_RETRY_DELAY_SECONDS,
    retry_writes=False,
)
session = cloudflare_client.session

# Shared policy and source configuration is defined in gateway_config.py.
blocklists = BLOCKLISTS

# Version tracking functions
def extract_version_from_description(description: str) -> Optional[str]:
    """
    Extract version from policy description.
    Returns: version string or None if not found
    """
    if not description:
        return None
    
    # Pattern to match ", Version: X.X.X" at the end of description
    match = re.search(r',\s*Version:\s*([^\s,]+)', description)
    if match:
        return match.group(1).strip()
    return None

def load_versions_from_policies(cached_rules: List[Dict]) -> Dict[str, str]:
    """Load versions only from policies owned by this updater."""
    versions = {}
    for filter_config in blocklists:
        filter_name = filter_config['name']
        rule = next((item for item in cached_rules if item.get('name') == filter_name), None)
        if rule and is_managed_policy(rule, filter_name):
            version = extract_version_from_description(rule.get('description', ''))
            if version:
                versions[filter_name] = version
                logger.debug(f"💾 Loaded version for {filter_name}: {version}")
    return versions

def build_description_with_version(filter_name: str, list_count: int, 
                                   domain_count: int, version: Optional[str]) -> str:
    """
    Build policy description with version info.
    Format: "Block domains from {filter_name} ({list_count} lists, {domain_count} domains), Version: {version}"
    """
    base_description = (
        f"{MANAGED_BY}; Block domains from "
        f"{filter_name} ({list_count} lists, {domain_count} domains)"
    )
    if version:
        return f"{base_description}, Version: {version}"
    return base_description

def fetch_blocklist_version(url: str, backup_url1: Optional[str], backup_url2: Optional[str], backup_url3: Optional[str], filter_name: str) -> Optional[str]:
    """Fetch blocklist header to extract version using streaming."""
    for fetch_url in [url, backup_url1, backup_url2, backup_url3]:
        if fetch_url is None:
            continue
        try:
            # Use iter_lines to handle gzip/encoding correctly and avoid downloading full file
            with requests.get(fetch_url, timeout=REQUEST_TIMEOUT, stream=True) as response:
                if response.status_code == 200:
                    # Scan first 15 lines for version info (most headers are at the top)
                    for i, line in enumerate(response.iter_lines(decode_unicode=True)):
                        if i > 15:
                            break
                        if not line:
                            continue
                        
                        line = line.strip()
                        if line.startswith('# Version:'):
                            version = line.replace('# Version:', '').strip()
                            logger.info(f"  ℹ️ Found version for {filter_name}: {version}")
                            return version
        except Exception as e:
            logger.warning(f"  ⚠️ Error fetching version from {fetch_url}: {e}")
            continue
    
    logger.warning(f"  ⚠️ No version info found for {filter_name}")
    return None

def should_update_filter(
    filter_config: Dict,
    cached_rules: List[Dict],
    cached_lists: Optional[List[Dict]] = None
) -> tuple:
    """
    Check if a filter needs updating based on version comparison AND policy existence.
    Returns: (should_update: bool, current_version: str, reason: str)
    """
    filter_name = filter_config['name']
    policy_name = filter_name

    # Detect a name collision before source or list mutation.
    policy = next((rule for rule in cached_rules if rule.get('name') == policy_name), None)
    if policy and not is_managed_policy(policy, filter_name):
        raise RuntimeError(
            f"Policy name collision: '{policy_name}' exists but is not owned by {MANAGED_BY}."
        )

    # Fresh start if flag set
    if Fresh_Start:
        return True, None, "Fresh_Start enabled"
    
    # Skip version check if disabled
    if not CHECK_VERSIONS:
        return True, None, "Version checking disabled"
    
    # Fetch current version from blocklist
    current_version = fetch_blocklist_version(
        filter_config['url'],
        filter_config.get('backup_url1'),
        filter_config.get('backup_url2'),
        filter_config.get('backup_url3'),
        filter_name
    )
    
    if not current_version:
        logger.warning("  ⚠️ Could not determine version, will update to be safe")
        return True, None, "Version unknown"
    
    # Manage only the exact policy created by this project.
    policy = next((rule for rule in cached_rules if rule.get('name') == policy_name), None)
    if not policy:
        logger.info(f"  ❓ No existing policy found, first run for {filter_name}")
        return True, current_version, "First run (no policy)"
    if not is_managed_policy(policy, filter_name):
        raise RuntimeError(
            f"Policy name collision: '{policy_name}' exists but is not owned by {MANAGED_BY}."
        )

    managed_lists = [item for item in (cached_lists or []) if is_managed_list(item, filter_name)]
    health_issues = policy_health_issues(
        policy, filter_name, [item.get('id') for item in managed_lists],
        filter_config.get('priority')
    )
    if health_issues:
        logger.warning("  ⚠️ Policy health check failed: %s", "; ".join(health_issues))
        return True, current_version, "Policy health check failed"

    # Extract version from policy description
    policy_description = policy.get('description', '')
    cached_version = extract_version_from_description(policy_description)
    
    if not cached_version:
        logger.warning("  ⚠️ Policy exists but no version info in description, treating as first run")
        return True, current_version, "No version in description (migrating)"
    
    if current_version != cached_version:
        logger.info(f"  🔔 Version changed: {cached_version} → {current_version}")
        return True, current_version, "Version changed"
    
    # Check if precedence matches
    target_precedence = filter_config.get('priority')
    current_precedence = policy.get('precedence')
    
    if target_precedence is not None and current_precedence != target_precedence:
        logger.info(f"  ⚠️ Precedence mismatch: {current_precedence} (current) ≠ {target_precedence} (target)")
        return True, current_version, f"Precedence mismatch ({current_precedence} -> {target_precedence})"
    
    logger.info(f"  ⏭️ Version unchanged ({current_version}), skipping update")
    return False, current_version, "Version unchanged"

# Sync API functions (for non-critical operations)
def api_request(
    method: str,
    url: str,
    data: Optional[Dict] = None,
    retries: int = MAX_RETRIES,
    backoff_factor: int = BACKOFF_FACTOR,
    timeout: int = REQUEST_TIMEOUT,
) -> requests.Response:
    """Compatibility wrapper around the repository-wide Cloudflare client."""
    assert_write_allowed(method)
    return cloudflare_client.request(
        method,
        url,
        json=data,
        retries=retries,
        backoff_factor=backoff_factor,
        timeout=timeout,
        retry_writes=False,
    )


def check_api_response(response: requests.Response, action: str) -> Dict:
    """Validate Cloudflare response using the shared response parser."""
    return parse_response(response, action)


def build_remote_domain_map(list_contents: Dict[str, List[str]]) -> Dict[str, str]:
    """Map domains to lists, refusing ambiguous multi-list duplicates.

    The updater expects a domain to have one canonical managed list owner. If an
    old/manual change has duplicated a domain across lists, stop before planning
    patches so a stale copy cannot silently survive the next synchronization.
    """
    remote_map: Dict[str, str] = {}
    duplicates: Dict[str, set[str]] = {}
    for list_id, domains in list_contents.items():
        for domain in domains:
            previous_list_id = remote_map.get(domain)
            if previous_list_id is not None and previous_list_id != list_id:
                duplicates.setdefault(domain, {previous_list_id}).add(list_id)
            else:
                remote_map[domain] = list_id

    if duplicates:
        examples = [
            f"{domain} ({', '.join(sorted(list_ids))})"
            for domain, list_ids in sorted(duplicates.items())[:10]
        ]
        suffix = (
            f"; and {len(duplicates) - len(examples)} more"
            if len(duplicates) > len(examples)
            else ""
        )
        raise RuntimeError(
            "Duplicate domains exist across multiple updater-owned Gateway lists. "
            "Refusing to update until the duplicate inventory is reviewed: "
            + "; ".join(examples)
            + suffix
        )
    return remote_map


def parse_blocklist(content: str) -> tuple:
    """Parse and normalize bare domains from the configured only-domains file."""
    domains = set()
    version = None
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('#'):
            if line.startswith('# Version:') and not version:
                version = line.partition(':')[2].strip() or None
            continue
        domain = line.rstrip('.').lower()
        if is_valid_domain(domain):
            domains.add(domain)
    return domains, version


def find_newly_created_managed_lists(
    initial_lists: List[Dict],
    current_lists: List[Dict],
    expected_names: List[str],
    filter_name: str,
) -> List[Dict]:
    """Find only newly-created, project-owned lists from this create batch.

    Matching exact expected names and excluding the original inventory prevents
    rollback from deleting unrelated or pre-existing Gateway resources.
    """
    initial_ids = {str(item.get("id")) for item in initial_lists if item.get("id")}
    expected = set(expected_names)
    discovered = []
    for item in current_lists:
        item_id = item.get("id")
        if (
            item_id
            and str(item_id) not in initial_ids
            and item.get("name") in expected
            and is_managed_list(item, filter_name)
        ):
            discovered.append(item)
    return discovered


def shared_list_ids_to_patch(
    patches: Dict, other_policy_refs: set
) -> List[str]:
    """Return list IDs this updater must not patch because another policy uses them."""
    return sorted(set(patches).intersection(other_policy_refs))


def policy_health_issues(
    rule: Dict, filter_name: str, list_ids: List[str], expected_precedence: Optional[int]
) -> List[str]:
    """Return configuration drift that must be repaired before an update can be skipped."""
    issues = []
    if rule.get('action') != 'block':
        issues.append("action is not block")
    if rule.get('enabled') is not True:
        issues.append("policy is disabled")
    if rule.get('filters') != ['dns']:
        issues.append("policy is not DNS-only")
    traffic = rule.get('traffic', '')
    if not traffic:
        issues.append("traffic expression is empty")
    expected_refs = {str(value) for value in list_ids if value}
    found_refs = set(GATEWAY_LIST_ID_RE.findall(traffic))
    if expected_refs != found_refs:
        issues.append("policy list references do not match updater-owned lists")
    if expected_precedence is not None and rule.get('precedence') != expected_precedence:
        issues.append("policy precedence differs from configuration")
    return issues


def validate_blocklist_size(
    target_domains: set,
    previous_domain_count: int,
    minimum_domain_count: Optional[int] = None,
    max_shrink_percent: Optional[float] = None,
    allow_large_shrink: Optional[bool] = None
) -> None:
    """Reject empty, unexpectedly small, or sharply reduced blocklist sources."""
    minimum = MIN_DOMAIN_COUNT if minimum_domain_count is None else minimum_domain_count
    shrink_limit = MAX_DOMAIN_SHRINK_PERCENT if max_shrink_percent is None else max_shrink_percent
    allow_shrink = ALLOW_LARGE_SHRINK if allow_large_shrink is None else allow_large_shrink
    if not target_domains:
        raise ValueError("Blocklist contains zero valid domains; refusing to modify Gateway.")
    if len(target_domains) < minimum:
        raise ValueError(
            f"Blocklist has only {len(target_domains):,} domains; minimum is {minimum:,}."
        )
    if previous_domain_count and not allow_shrink:
        drop_percent = 100 * (previous_domain_count - len(target_domains)) / previous_domain_count
        if drop_percent > shrink_limit:
            raise ValueError(
                f"Blocklist shrank by {drop_percent:.1f}% "
                f"({previous_domain_count:,} to {len(target_domains):,}); "
                f"limit is {shrink_limit:.1f}%. Set ALLOW_LARGE_SHRINK=true "
                "for one intentional large reduction."
            )


def resolve_gateway_list_limit(configured_limit: int, current_list_count: int) -> int:
    """Use an explicit verified ceiling, or default to current usage (no list growth)."""
    if current_list_count < 0:
        raise ValueError("Current Gateway list count cannot be negative.")
    if configured_limit < 0:
        raise ValueError("MAX_GATEWAY_LISTS cannot be negative.")
    if configured_limit == 0:
        return current_list_count
    if configured_limit < current_list_count:
        raise ValueError(
            f"Configured MAX_GATEWAY_LISTS={configured_limit} is below current usage "
            f"({current_list_count}); refusing to run with an impossible ceiling."
        )
    return configured_limit


def estimate_final_list_count(
    account_list_count: int, empty_managed_lists: int, new_lists_required: int
) -> int:
    """Estimate total Gateway lists after empty updater lists are removed."""
    return account_list_count - empty_managed_lists + new_lists_required

def chunker(seq: List[str], size: int):
    """Split a sequence into chunks of specified size."""
    for i in range(0, len(seq), size):
        yield seq[i:i + size]

def get_all_paginated(endpoint: str, per_page: int = 100) -> List[Dict]:
    """Use the shared defensive paginator with the updater's retry settings."""
    if per_page < 1:
        raise ValueError("per_page must be at least 1.")

    safe_endpoint = endpoint.replace(account_id, "[HIDDEN]")

    def fetch_page(page: int) -> Dict:
        separator = "&" if "?" in endpoint else "?"
        url = f"{endpoint}{separator}per_page={per_page}&page={page}"
        response = api_request("GET", url)
        return check_api_response(response, f"getting {safe_endpoint} page {page}")

    started = time.monotonic()
    items = paginate_collection(
        safe_endpoint,
        fetch_page,
        per_page=per_page,
        max_pages=MAX_PAGINATION_PAGES,
        delay=API_DELAY,
        logger=logger,
    )
    logger.info(
        "☄️ Fetched %s unique items from %s (%.1fs)",
        len(items), safe_endpoint, time.monotonic() - started,
    )
    return items


# Async API functions
async def async_api_request(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    data: Optional[Dict] = None,
) -> Dict:
    """Compatibility wrapper around the shared async Cloudflare request helper."""
    assert_write_allowed(method)
    is_read_only = method.upper() in READ_ONLY_METHODS
    return await shared_async_api_request(
        session,
        method,
        url,
        data,
        timeout=REQUEST_TIMEOUT,
        # Cloudflare explicitly rejects HTTP 429 writes, so they are safe to retry.
        # Transport failures and 5xx writes remain non-retriable in the shared helper.
        retries=MAX_RETRIES if is_read_only else WRITE_RATE_LIMIT_RETRIES,
        backoff_factor=BACKOFF_FACTOR,
        max_retry_delay=MAX_RETRY_DELAY_SECONDS,
        write_min_interval=GATEWAY_WRITE_MIN_INTERVAL_SECONDS,
    )


async def async_delete_list(session: aiohttp.ClientSession, semaphore: asyncio.Semaphore,
                            list_id: str, list_name: str) -> bool:
    """Delete a single list asynchronously."""
    async with semaphore:
        try:
            url = f"{base_url}/lists/{list_id}"
            result = await async_api_request(session, 'DELETE', url)
            
            if result['status'] == 200 and result.get('data', {}).get('success') is True:
                logger.info(f"  🧹 Deleted list: {list_name}")
                await asyncio.sleep(API_DELAY)
                return True
            else:
                logger.warning(f"  ⚠️ Failed to delete {list_name}: {result['status']}")
                return False
        except Exception as e:
            logger.warning(f"  ⚠️ Error deleting {list_name}: {e}")
            return False

async def async_create_list(session: aiohttp.ClientSession, semaphore: asyncio.Semaphore,
                           list_name: str, filter_name: str, chunk_num: int, 
                           total_chunks: int, domains: List[str]) -> Optional[str]:
    """Create a single list asynchronously."""
    async with semaphore:
        try:
            data_payload = {
                "name": list_name,
                "type": "DOMAIN",
                "description": f"{MANAGED_BY}; {filter_name} Chunk {chunk_num}/{total_chunks}",
                "items": [{"value": domain} for domain in domains]
            }
            
            url = f"{base_url}/lists"
            result = await async_api_request(session, 'POST', url, data_payload)
            
            if (
                result['status'] == 200
                and result['data'].get('success') is True
                and result['data'].get('result', {}).get('id')
            ):
                list_id = result['data']['result']['id']
                logger.info(f"  🛠️ Created list {chunk_num}/{total_chunks}: {list_name}")
                await asyncio.sleep(API_DELAY)
                return list_id
            else:
                logger.error(f"🚫 Failed to create {list_name}: {result}")
                return None
        except Exception as e:
            logger.error(f"🚫 Error creating {list_name}: {e}")
            return None

async def async_delete_lists_batch(lists_to_delete: List[Dict]) -> int:
    """Delete multiple lists in parallel."""
    if not lists_to_delete:
        return 0
    
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
    
    async with shared_client_session(headers=headers) as session:
        tasks = [
            async_delete_list(session, semaphore, lst['id'], lst['name'])
            for lst in lists_to_delete
        ]
        results = await asyncio.gather(*tasks)
    
    return sum(1 for r in results if r)

async def async_create_lists_batch(chunks: List[List[str]], filter_name: str, 
                                  list_prefix: str) -> List[str]:
    """Create multiple lists in parallel."""
    if not chunks:
        return []
    
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
    
    async with shared_client_session(headers=headers) as session:
        tasks = [
            async_create_list(session, semaphore, f"{list_prefix}{i}", 
                            filter_name, i, len(chunks), chunk)
            for i, chunk in enumerate(chunks, 1)
        ]
        results = await asyncio.gather(*tasks)
    
    return [list_id for list_id in results if list_id is not None]

async def async_get_list_items(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    list_id: str
) -> List[str]:
    """Fetch all items for one list under the shared request limit.

    Duplicate-page detection also protects against responses that ignore page
    parameters or omit pagination metadata.
    """
    all_items: List[str] = []
    seen_values = set()
    seen_page_signatures = set()
    per_page = 1000

    async with semaphore:
        for page in range(1, MAX_PAGINATION_PAGES + 1):
            url = f"{base_url}/lists/{list_id}/items?per_page={per_page}&page={page}"
            result = await async_api_request(session, 'GET', url)
            data = result.get('data', {})
            if result.get('status') != 200 or data.get('success') is not True:
                raise RuntimeError(
                    f"Failed to fetch list {list_id} page {page}: "
                    f"HTTP {result.get('status')} {data.get('errors', [])}"
                )

            items = data.get('result')
            if not isinstance(items, list):
                raise RuntimeError(f"Invalid item collection for list {list_id}, page {page}.")
            if not items:
                break

            page_signature = json.dumps(items, sort_keys=True, separators=(',', ':'))
            if page_signature in seen_page_signatures:
                info = data.get('result_info') or {}
                total = info.get('total_count')
                if total is not None and len(all_items) < total:
                    raise RuntimeError(
                        f"Repeated page {page} for list {list_id} before all "
                        f"{total} items were retrieved."
                    )
                logger.warning(
                    "⚠️ List %s returned a repeated item page; stopping pagination safely.",
                    list_id
                )
                break
            seen_page_signatures.add(page_signature)

            for item in items:
                if isinstance(item, dict) and item.get('value'):
                    value = item['value']
                    if value not in seen_values:
                        seen_values.add(value)
                        all_items.append(value)

            info = data.get('result_info') or {}
            total = info.get('total_count')
            if total is not None and len(all_items) >= total:
                break
            if total is None and len(items) < per_page:
                break
            if page < MAX_PAGINATION_PAGES:
                await asyncio.sleep(API_DELAY)
        else:
            raise RuntimeError(
                f"List-item pagination exceeded MAX_PAGINATION_PAGES="
                f"{MAX_PAGINATION_PAGES} for list {list_id}."
            )

    return all_items

async def async_patch_list(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    list_id: str,
    list_name: str,
    remove: List[str],
    append: List[str],
) -> Optional[bool]:
    """Patch a list; return None when a write may have committed ambiguously.

    On an ambiguous transport/5xx outcome, read the list back. A fully verified
    result is accepted. Any partial or unverifiable outcome is marked uncertain
    so the caller can include this list in its compensating rollback.
    """
    if not remove and not append:
        return True

    payload = {}
    if remove:
        payload["remove"] = remove
    if append:
        payload["append"] = [{"value": domain} for domain in append]

    url = f"{base_url}/lists/{list_id}"
    try:
        async with semaphore:
            result = await async_api_request(session, "PATCH", url, payload)
    except Exception as exc:
        logger.warning(
            "⚠️ Patch response for %s is ambiguous; verifying remote state: %s",
            list_name, exc,
        )
        try:
            remote_values = set(
                await async_get_list_items(session, semaphore, list_id)
            )
        except Exception as verify_error:
            logger.error(
                "🚫 Could not verify ambiguous patch for %s: %s",
                list_name, verify_error,
            )
            return None

        fully_applied = (
            all(value in remote_values for value in append)
            and all(value not in remote_values for value in remove)
        )
        if fully_applied:
            logger.info(
                "✅ Ambiguous patch for %s was verified by reading the list back.",
                list_name,
            )
            return True
        logger.error(
            "⚠️ Patch outcome for %s is partial or unknown; caller must roll it back.",
            list_name,
        )
        return None

    if result["status"] == 200 and result.get("data", {}).get("success") is True:
        logger.info(f"  ♻️ Patched {list_name}: -{len(remove)} / +{len(append)}")
        await asyncio.sleep(API_DELAY)
        return True

    if result["status"] >= 500:
        # A server error does not prove the write was rejected.
        try:
            remote_values = set(
                await async_get_list_items(session, semaphore, list_id)
            )
        except Exception as verify_error:
            logger.error(
                "🚫 Could not verify server-error patch for %s: %s",
                list_name, verify_error,
            )
            return None
        fully_applied = (
            all(value in remote_values for value in append)
            and all(value not in remote_values for value in remove)
        )
        if fully_applied:
            logger.info(
                "✅ Server-error patch for %s was verified by reading the list back.",
                list_name,
            )
            return True
        logger.error(
            "⚠️ Server-error patch for %s is partial or unknown; rollback is required.",
            list_name,
        )
        return None

    if result["status"] == 400 or result["status"] == 429:
        logger.warning(
            "⚠️ Patch rejected for %s: %s - %s",
            list_name, result["status"], result.get("data", {}),
        )
        return False

    logger.warning(
        "⚠️ Patch failed for %s: %s - %s",
        list_name, result.get("status"), result.get("data", {}),
    )
    return False

async def async_update_policy(session: aiohttp.ClientSession, policy_id: str,
                              policy_data: Dict) -> bool:
    """Update an existing policy and verify the returned Cloudflare state."""
    try:
        result = await async_api_request(session, 'PUT', f"{base_url}/rules/{policy_id}", policy_data)
        data = result.get('data', {})
        if (
            result.get('status') == 200
            and data.get('success') is True
            and policy_response_matches(data.get('result'), policy_data)
        ):
            logger.info(f"🏆 Updated and verified policy: {policy_data['name']}")
            return True
        logger.error(
            "🚫 Policy update not verified for %s: HTTP %s; %s",
            policy_data.get('name'), result.get('status'), data.get('errors', [])
        )
        return False
    except Exception as e:
        logger.error(f"🚫 Error updating policy {policy_data['name']}: {e}")
        return False

def policy_response_matches(actual: Optional[Dict], expected: Dict) -> bool:
    """Verify the key fields returned by Cloudflare after a policy write."""
    if not isinstance(actual, dict):
        return False
    if actual.get('name') != expected.get('name'):
        return False
    if actual.get('action') != 'block' or actual.get('enabled') is not True:
        return False
    if actual.get('filters') != ['dns']:
        return False
    if actual.get('precedence') != expected.get('precedence'):
        return False
    expected_refs = set(GATEWAY_LIST_ID_RE.findall(expected.get('traffic', '')))
    returned_refs = set(GATEWAY_LIST_ID_RE.findall(actual.get('traffic', '')))
    return bool(expected_refs) and expected_refs == returned_refs


def update_policy_for_filter(filter_config: Dict, final_list_ids: List[str],
                             target_domain_count: int, cached_rules: List[Dict],
                             version: Optional[str] = None) -> bool:
    """Update only the policy owned by this updater."""
    filter_name = filter_config["name"]
    if not final_list_ids:
        logger.error("⚠️ Refusing to create a policy with zero managed lists.")
        return False
    expression = " or ".join([f"any(dns.domains[*] in ${lid})" for lid in final_list_ids])
    priority = filter_config.get('priority', 99)
    description = build_description_with_version(
        filter_name, len(final_list_ids), target_domain_count, version
    )
    payload = {
        "action": "block",
        "description": description,
        "enabled": True,
        "filters": ["dns"],
        "name": filter_name,
        "precedence": priority,
        "traffic": expression
    }

    existing = next((item for item in cached_rules if item.get('name') == filter_name), None)
    if existing and not is_managed_policy(existing, filter_name):
        raise RuntimeError(
            f"Policy name collision: '{filter_name}' exists but is not owned by {MANAGED_BY}."
        )
    if existing:
        async def run_update():
            async with shared_client_session(headers=headers) as client:
                return await async_update_policy(client, existing['id'], payload)
        return _run_async(run_update())

    try:
        response = api_request('POST', f"{base_url}/rules", payload)
        data = check_api_response(response, f"creating policy {filter_name}")
        if policy_response_matches(data.get('result'), payload):
            logger.info("✅ Created and verified policy %s", filter_name)
            return True
        logger.error("🚫 Created policy response did not match expected state.")
        return False
    except Exception as e:
        logger.error("🚫 Failed to create policy %s: %s", filter_name, e)
        return False

def process_filter_async(filter_config: Dict, cached_lists: List[Dict], 
                        cached_rules: List[Dict]) -> Dict:
    """Process a filter with diff-based updates."""
    filter_name = filter_config["name"]
    primary_url = filter_config["url"]
    backup_url1 = filter_config.get("backup_url1")
    backup_url2 = filter_config.get("backup_url2")
    backup_url3 = filter_config.get("backup_url3")
    list_prefix = f"{filter_name.replace(' ', '_')}_List_"
    policy_name = filter_name

    logger.info(f"{'='*60}")
    logger.info(f"🧵 Processing filter (DIFF-SYNC): {filter_name}")
    logger.info(f"{'='*60}")

    # Fetch blocklist source
    fetched = False
    content = None
    for url in [primary_url, backup_url1, backup_url2, backup_url3]:
        if url is None:
            continue
        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT)
            if response.status_code == 200:
                content = response.text
                fetched = True
                logger.info(f"🔗 Successfully fetched from {url}")
                break
        except Exception as e:
            logger.warning(f"⚠️ Error fetching from {url}: {e}")

    if not fetched:
        return {'success': False, 'filter': filter_name}

    # Parse and normalize domains from the source.
    target_domains, current_version = parse_blocklist(content)
    if current_version:
        logger.info(f"🚿 Extracted version from blocklist: {current_version}")

    logger.info(f"🎯 Target domains: {len(target_domains):,}")

    if not target_domains:
        logger.error("🚫 Source contains no valid domains. Refusing to modify Gateway.")
        return {'success': False, 'filter': filter_name}

    # Identify existing lists for this filter
    matching_prefix_lists = [
        item for item in cached_lists if item.get('name', '').startswith(list_prefix)
    ]
    existing_lists = [item for item in matching_prefix_lists if is_managed_list(item, filter_name)]
    unmanaged_collisions = [item for item in matching_prefix_lists if not is_managed_list(item, filter_name)]
    if unmanaged_collisions:
        logger.warning(
            "⚠️ Leaving same-prefix lists without an updater ownership description untouched: %s",
            ", ".join(item.get('name', '<unnamed>') for item in unmanaged_collisions)
        )
    # Sort by chunk number
    try:
        existing_lists.sort(key=lambda x: int(x['name'].replace(list_prefix, '')) if x['name'].replace(list_prefix, '').isdigit() else 999999)
    except (KeyError, TypeError, ValueError):
        logger.warning("Could not sort updater-owned lists by numeric chunk suffix.")
        
    logger.info(f"ℹ️ Found {len(existing_lists)} existing lists for {filter_name}")

    # FRESH_START is now a forced, non-destructive diff refresh. The existing policy
    # stays active until the replacement list references are verified.
    if Fresh_Start:
        logger.warning("FRESH_START is non-destructive; using diff synchronization.")

    # Fetch current Cloudflare content (ASYNC)
    remote_domain_to_list_map = {} # domain -> list_id
    list_capacities = {} # list_id -> current_count

    async def fetch_all_current_content():
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        async with shared_client_session(headers=headers) as session:
            tasks = [
                async_get_list_items(session, semaphore, lst['id'])
                for lst in existing_lists
            ]
            results = await asyncio.gather(*tasks)
            
            contents_by_list = {}
            for i, domains in enumerate(results):
                lst = existing_lists[i]
                list_capacities[lst['id']] = len(domains)
                contents_by_list[str(lst['id'])] = domains
            remote_domain_to_list_map.update(build_remote_domain_map(contents_by_list))
    
    if existing_lists:
        logger.info("📡 Fetching current list contents from Cloudflare...")
        _run_async(fetch_all_current_content())

    validate_blocklist_size(target_domains, len(remote_domain_to_list_map))

    # Calculate Diff
    current_remote_domains = set(remote_domain_to_list_map.keys())
    
    # Domains to remove: in Gateway but not in Target
    to_remove = current_remote_domains - target_domains
    
    # Domains to add: in Target but not in Gateway
    to_add = list(target_domains - current_remote_domains)
    
    logger.info("⚖️ Diff analysis:")
    logger.info(f"  ➖ To remove: {len(to_remove)}")
    logger.info(f"  ➕ To add:    {len(to_add)}")
    logger.info(f"  🟰 Unchanged: {len(target_domains) - len(to_add)}")

    # Apply Patches (ASYNC)
    
    # Group removals by list
    removals_by_list = {} # list_id -> [domains]
    for domain in to_remove:
        list_id = remote_domain_to_list_map[domain]
        if list_id not in removals_by_list:
            removals_by_list[list_id] = []
        removals_by_list[list_id].append(domain)

    patches = {} # list_id -> {'remove': [], 'append': []}

    # Plan removals
    for list_id, domains in removals_by_list.items():
        if list_id not in patches:
            patches[list_id] = {'remove': [], 'append': []}
        patches[list_id]['remove'] = domains
        # Update capacity locally
        list_capacities[list_id] -= len(domains)

    # ── Rebalance: drain surplus lists when the filter has shrunk ────────────
    ideal_list_count = max(1, -(-len(target_domains) // CHUNK_SIZE))  # ceil division

    if len(existing_lists) > ideal_list_count:
        surplus_lists = existing_lists[ideal_list_count:]

        logger.info(
            f"🗜️ Rebalancing: {len(existing_lists)} lists exist, "
            f"{ideal_list_count} needed. Draining {len(surplus_lists)} surplus list(s)..."
        )

        for lst in surplus_lists:
            list_id = lst['id']

            # All domains currently in this list (pre-patch state)
            all_domains_in_list = [d for d, lid in remote_domain_to_list_map.items() if lid == list_id]

            # Domains still in target_domains (not globally removed) that need rehoming
            domains_to_rehome = [d for d in all_domains_in_list if d not in to_remove]

            if domains_to_rehome:
                # Queue them for placement into kept lists
                to_add.extend(domains_to_rehome)
                # Remove from the map so capacity logic below doesn't double-count
                for d in domains_to_rehome:
                    del remote_domain_to_list_map[d]

            # Wipe this list entirely (covers both globally-removed and rehomed domains)
            if list_id not in patches:
                patches[list_id] = {'remove': [], 'append': []}
            patches[list_id]['remove'] = all_domains_in_list
            list_capacities[list_id] = 0
    # ─────────────────────────────────────────────────────────────────────────

    # Plan additions — only fill kept lists (surplus lists are wiped above)
    lists_to_fill = existing_lists[:ideal_list_count]
    for lst in lists_to_fill:
        list_id = lst['id']
        current_cap = list_capacities.get(list_id, 0)
        space = CHUNK_SIZE - current_cap

        if space > 0 and to_add:
            chunk_add = to_add[:space]
            to_add = to_add[space:]

            if list_id not in patches:
                patches[list_id] = {'remove': [], 'append': []}
            patches[list_id]['append'] = chunk_add
            list_capacities[list_id] += len(chunk_add)

    # Capacity preflight before the first mutation.
    chunks_to_create = list(chunker(to_add, CHUNK_SIZE))
    empty_managed_count = sum(
        1 for item in existing_lists if list_capacities.get(item['id'], 0) == 0
    )
    projected_list_count = estimate_final_list_count(
        len(cached_lists), empty_managed_count, len(chunks_to_create)
    )
    # New lists are created before obsolete empty lists are removed, so guard
    # the temporary peak rather than only the final projected count.
    temporary_list_count = len(cached_lists) + len(chunks_to_create)
    effective_list_limit = resolve_gateway_list_limit(MAX_GATEWAY_LISTS, len(cached_lists))
    if temporary_list_count > effective_list_limit:
        quota_mode = "explicit configured ceiling" if MAX_GATEWAY_LISTS else "fail-closed current-usage ceiling"
        raise RuntimeError(
            f"Update may temporarily need {temporary_list_count} Gateway lists "
            f"(after cleanup: {projected_list_count}), above the {quota_mode} "
            f"of {effective_list_limit}; no list changes were started. "
            "Verify the account's actual Cloudflare Gateway list allowance before "
            "setting MAX_GATEWAY_LISTS to a higher value."
        )
    warning_threshold = MAX_LISTS_WARNING or effective_list_limit
    if temporary_list_count > warning_threshold:
        logger.warning(
            "⚠️ Peak Gateway list usage may reach %s/%s before cleanup "
            "(projected after cleanup: %s).",
            temporary_list_count, effective_list_limit, projected_list_count
        )

    # Preview the same ownership and cross-policy reference decisions used by
    # the real cleanup path. New lists receive names here, but no remote IDs.
    other_policy_refs = referenced_list_ids(cached_rules, excluded_policy_ids={
        rule.get('id') for rule in cached_rules if rule.get('name') == policy_name
    })

    # A list shared with another policy is outside this updater's exclusive
    # control. Fail closed before any mutation if this run would patch it.
    shared_lists_to_patch = shared_list_ids_to_patch(patches, other_policy_refs)
    if shared_lists_to_patch:
        shared_names = [
            item.get("name", item.get("id"))
            for item in existing_lists if item.get("id") in shared_lists_to_patch
        ]
        raise RuntimeError(
            "Refusing to update because managed lists are referenced by other "
            "Gateway policies: " + ", ".join(shared_names)
        )

    if DRY_RUN:
        list_by_id = {item['id']: item for item in existing_lists}
        preview_lists_to_delete = []
        preview_final_list_ids = []
        for item in existing_lists:
            list_id = item['id']
            if list_capacities.get(list_id, 0) == 0:
                if list_id in other_policy_refs:
                    preview_final_list_ids.append(list_id)
                else:
                    preview_lists_to_delete.append(item)
            else:
                preview_final_list_ids.append(list_id)

        current_max_chunk = 0
        for item in existing_lists:
            suffix = item.get('name', '').replace(list_prefix, '', 1)
            if suffix.isdigit():
                current_max_chunk = max(current_max_chunk, int(suffix))
        preview_new_lists = [
            {"name": f"{list_prefix}{current_max_chunk + index}", "entry_count": len(chunk)}
            for index, chunk in enumerate(chunks_to_create, 1)
        ]

        existing_policy = next(
            (item for item in cached_rules if item.get('name') == policy_name),
            None,
        )
        patch_plan = []
        for list_id, patch in sorted(patches.items(), key=lambda pair: pair[0]):
            item = list_by_id.get(list_id, {})
            patch_plan.append({
                "list_name": item.get("name", list_id),
                "remove_count": len(patch["remove"]),
                "append_count": len(patch["append"]),
            })

        plan = {
            "schema_version": 1,
            "mode": "dry_run",
            "status": "plan_ready",
            "generated_at": datetime.now().astimezone().isoformat(),
            "filter": filter_name,
            "source": {
                "version": current_version,
                "target_domain_count": len(target_domains),
            },
            "current_state": {
                "account_list_count": len(cached_lists),
                "managed_list_count": len(existing_lists),
                "current_domain_count": len(current_remote_domains),
            },
            "changes": {
                "new_source_domains": len(target_domains - current_remote_domains),
                "source_domains_to_remove": len(to_remove),
                "list_patches": patch_plan,
                "list_entry_removals": sum(len(patch["remove"]) for patch in patches.values()),
                "list_entry_additions": (
                    sum(len(patch["append"]) for patch in patches.values())
                    + sum(len(chunk) for chunk in chunks_to_create)
                ),
                "new_lists": preview_new_lists,
                "lists_to_delete": [
                    {"name": item.get("name"), "id": item.get("id")}
                    for item in preview_lists_to_delete
                ],
                "managed_lists_after_plan": len(preview_final_list_ids) + len(preview_new_lists),
            },
            "capacity": {
                "verified_configured_limit": effective_list_limit,
                "projected_peak_account_lists": temporary_list_count,
                "projected_account_lists_after_cleanup": (
                    len(cached_lists) - len(preview_lists_to_delete) + len(preview_new_lists)
                ),
                "warning_threshold": warning_threshold,
                "per_list_entry_limit": CHUNK_SIZE,
            },
            "policy": {
                "action": "update" if existing_policy else "create",
                "name": policy_name,
                "existing_policy_id": existing_policy.get("id") if existing_policy else None,
                "planned_list_reference_count": len(preview_final_list_ids) + len(preview_new_lists),
            },
            "safety": {
                "cloudflare_writes_performed": False,
                "writes_blocked_at_request_layer": True,
                "manual_review_required_before_running_update": not AUTO_APPLY_AFTER_DRY_RUN,
                "automatic_apply_after_preflight": AUTO_APPLY_AFTER_DRY_RUN,
            },
        }
        write_dry_run_report(plan)
        logger.info("🧪 DRY RUN COMPLETE — no Cloudflare resources were changed.")
        logger.info(
            "Preview: %s patches, %s new lists, %s empty lists marked for deletion.",
            len(patch_plan), len(preview_new_lists), len(preview_lists_to_delete),
        )
        return {
            "success": True,
            "dry_run": True,
            "filter": filter_name,
            "domains": len(target_domains),
            "lists": len(preview_final_list_ids) + len(preview_new_lists),
            "lists_created": 0,
            "planned_lists_created": len(preview_new_lists),
        }

    # Track successful list mutations so a failed batch can be compensated.
    successfully_patched = []

    async def rollback_patches(list_ids: List[str]) -> List[str]:
        if not list_ids:
            return []
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        async with shared_client_session(headers=headers) as session:
            tasks = []
            for list_id in list_ids:
                patch_data = patches[list_id]
                list_name = next(
                    (item['name'] for item in existing_lists if item['id'] == list_id), list_id
                )
                tasks.append(async_patch_list(
                    session, semaphore, list_id, f"rollback {list_name}",
                    patch_data['append'], patch_data['remove']
                ))
            results = await asyncio.gather(*tasks)
        return [list_id for list_id, ok in zip(list_ids, results) if not ok]

    async def execute_patches():
        semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
        patch_ids = list(patches.keys())
        async with shared_client_session(headers=headers) as session:
            tasks = []
            for list_id, patch_data in patches.items():
                list_name = next(
                    (item['name'] for item in existing_lists if item['id'] == list_id), list_id
                )
                tasks.append(async_patch_list(
                    session, semaphore, list_id, list_name,
                    patch_data['remove'], patch_data['append']
                ))
            results = await asyncio.gather(*tasks)
        # An uncertain patch may have changed the remote list. Include it in
        # the compensating rollback, but never continue to policy advancement.
        successful_ids = [
            list_id for list_id, result in zip(patch_ids, results)
            if result is True
        ]
        rollback_ids = [
            list_id for list_id, result in zip(patch_ids, results)
            if result is True or result is None
        ]
        failed_names = [
            next((item['name'] for item in existing_lists if item['id'] == list_id), list_id)
            for list_id, result in zip(patch_ids, results)
            if result is False or result is None
        ]
        ambiguous_names = [
            next((item['name'] for item in existing_lists if item['id'] == list_id), list_id)
            for list_id, result in zip(patch_ids, results)
            if result is None
        ]
        if failed_names:
            rollback_failures = await rollback_patches(rollback_ids)
            details = "List patch failures: " + ", ".join(failed_names)
            if ambiguous_names:
                details += "; ambiguous patch outcomes were included in rollback: " + ", ".join(ambiguous_names)
            if rollback_failures:
                details += "; rollback failed for list IDs: " + ", ".join(rollback_failures)
            raise RuntimeError(details + "; policy was not advanced.")
        successfully_patched.extend(successful_ids)

    if patches:
        logger.info(f"⚡ Executing {len(patches)} patches...")
        _run_async(execute_patches())
    else:
        logger.info("No patches needed for existing lists.")

    # Create New Lists for remaining additions
    new_list_ids = []
    if to_add:
        logger.info(f"Creating new lists for {len(to_add)} remaining domains...")
        chunks = chunks_to_create

        # Determine next chunk number
        current_max_chunk = 0
        for lst in existing_lists:
            try:
                num = int(lst['name'].replace(list_prefix, ''))
                current_max_chunk = max(current_max_chunk, num)
            except (KeyError, TypeError, ValueError):
                logger.warning("Ignoring list with a non-numeric chunk suffix: %s", lst.get('name'))
        
        # Determine exact names before creating chunks so a partial batch can
        # reconcile creates whose HTTP responses were lost.
        chunk_numbers = [current_max_chunk + 1 + i for i in range(len(chunks))]
        chunk_names = [f"{list_prefix}{number}" for number in chunk_numbers]

        async def create_new_chunks():
            semaphore = asyncio.Semaphore(MAX_CONCURRENT_REQUESTS)
            async with shared_client_session(headers=headers) as session:
                tasks = []
                for chunk, chunk_num, list_name in zip(chunks, chunk_numbers, chunk_names):
                    tasks.append(async_create_list(
                        session, semaphore, list_name, filter_name,
                        chunk_num, len(chunks) + current_max_chunk, chunk
                    ))
                return await asyncio.gather(*tasks)

        created_ids = _run_async(create_new_chunks())
        new_list_ids = [lid for lid in created_ids if lid]
        if len(new_list_ids) != len(chunks):
            rollback_failures = _run_async(rollback_patches(successfully_patched))
            if rollback_failures:
                logger.error(
                    "🚫 Rollback incomplete for existing lists: %s",
                    ", ".join(rollback_failures)
                )

            # Include successful POST responses immediately, then reconcile the
            # complete inventory for creates that may have committed remotely
            # even though their response was lost or failed.
            cleanup_by_id = {
                str(list_id): {"id": str(list_id), "name": chunk_names[index]}
                for index, list_id in enumerate(created_ids)
                if list_id
            }
            reconciliation_error = None
            try:
                latest_lists = get_all_paginated(f"{base_url}/lists")
                for item in find_newly_created_managed_lists(
                    cached_lists, latest_lists, chunk_names, filter_name
                ):
                    cleanup_by_id[str(item["id"])] = {
                        "id": str(item["id"]),
                        "name": item.get("name", str(item["id"])),
                    }
            except Exception as exc:
                reconciliation_error = exc
                logger.error(
                    "Could not reconcile the full Gateway inventory after a partial "
                    "create batch: %s. Check these exact names manually: %s",
                    exc, ", ".join(chunk_names)
                )

            if cleanup_by_id:
                removed = _run_async(async_delete_lists_batch(list(cleanup_by_id.values())))
                logger.warning(
                    "⚠️ Removed %s/%s new lists after an incomplete create batch.",
                    removed, len(cleanup_by_id)
                )

            if reconciliation_error:
                raise RuntimeError(
                    f"Only {len(new_list_ids)}/{len(chunks)} new lists returned IDs; "
                    "the updater could not verify all ambiguous creates. Policy was "
                    "not advanced. Inspect the exact chunk names listed above."
                ) from reconciliation_error

            raise RuntimeError(
                f"Only {len(new_list_ids)}/{len(chunks)} new lists were created; "
                f"reconciled and attempted cleanup of {len(cleanup_by_id)} new "
                "project-owned lists. Policy was not advanced."
            )


    # Identify empty lists and prepare final list IDs. Never delete a list referenced
    # by another Gateway policy, even if the list was originally created by this updater.
    lists_to_delete = []
    final_list_ids = []
    for lst in existing_lists:
        if list_capacities.get(lst['id'], 0) == 0:
            if lst['id'] in other_policy_refs:
                logger.warning(
                    "⚠️ Keeping empty managed list %s because another Gateway policy references it.",
                    lst.get('name', lst['id'])
                )
                final_list_ids.append(lst['id'])
            else:
                lists_to_delete.append(lst)
        else:
            final_list_ids.append(lst['id'])
    
    final_list_ids.extend(new_list_ids)

    # Update/Create Policy FIRST (this removes references to empty lists)
    policy_success = update_policy_for_filter(filter_config, final_list_ids, len(target_domains), cached_rules, current_version)
    
    # If policy advancement failed after list mutations, restore the prior
    # policy first. Only after that restoration is verified may list contents
    # be compensated and newly-created lists removed. If restoration cannot be
    # confirmed, preserve list data and stop for manual reconciliation.
    if not policy_success:
        existing_policy = next(
            (item for item in cached_rules if item.get("name") == policy_name),
            None,
        )
        policy_restored = False
        if existing_policy and is_managed_policy(existing_policy, filter_name):
            original_payload = {
                key: existing_policy.get(key)
                for key in ("action", "description", "enabled", "filters", "name", "precedence", "traffic")
                if key in existing_policy
            }

            async def restore_previous_policy():
                async with shared_client_session(headers=headers) as client:
                    return await async_update_policy(
                        client, existing_policy["id"], original_payload
                    )

            policy_restored = _run_async(restore_previous_policy())
        elif existing_policy is None:
            # First-run POST may have committed even if its response was lost.
            # Reconcile by reading policy state before deciding whether list
            # compensation is safe.
            try:
                latest_rules = get_all_paginated(f"{base_url}/rules")
                observed_policy = next(
                    (item for item in latest_rules if item.get("name") == policy_name),
                    None,
                )
                if observed_policy is None:
                    policy_restored = True
                elif is_managed_policy(observed_policy, filter_name):
                    response = api_request(
                        "DELETE", f"{base_url}/rules/{observed_policy['id']}"
                    )
                    check_api_response(response, f"removing partially-created policy {policy_name}")
                    verify_rules = get_all_paginated(f"{base_url}/rules")
                    policy_restored = not any(
                        item.get("id") == observed_policy.get("id")
                        for item in verify_rules
                    )
            except Exception as recovery_error:
                logger.error(
                    "Could not reconcile a possibly-created first-run policy: %s",
                    recovery_error,
                )

        if not policy_restored:
            raise RuntimeError(
                "Policy update failed after list mutations, and the previous "
                "policy state could not be confirmed restored. List data was "
                "left in place to avoid breaking a possibly-updated policy. "
                "Inspect Gateway policy and list state before another update."
            )

        rollback_failures = _run_async(rollback_patches(successfully_patched))
        deleted_new = 0
        if new_list_ids:
            created_for_cleanup = [
                {"id": list_id, "name": f"new managed list {list_id}"}
                for list_id in new_list_ids
            ]
            deleted_new = _run_async(async_delete_lists_batch(created_for_cleanup))
        if rollback_failures or deleted_new != len(new_list_ids):
            raise RuntimeError(
                "Policy update failed; previous policy was restored, but "
                f"compensation was incomplete. List rollback failures: "
                f"{rollback_failures}; new lists removed: {deleted_new}/{len(new_list_ids)}."
            )
        return {"success": False, "filter": filter_name, "rolled_back": True}

    # Now delete empty lists after policy no longer references them

    if lists_to_delete:
        logger.info(f"Deleting {len(lists_to_delete)} empty lists after policy verification...")
        deleted_count = _run_async(async_delete_lists_batch(lists_to_delete))
        if deleted_count != len(lists_to_delete):
            raise RuntimeError(
                f"Policy was updated but only {deleted_count}/{len(lists_to_delete)} "
                "empty lists were removed; the next run can retry cleanup."
            )

    return {
        'success': True,
        'filter': filter_name,
        'domains': len(target_domains),
        'lists': len(final_list_ids),
        'lists_created': len(new_list_ids)
    }



# Execution
if __name__ == "__main__":
    logger.info("🎬 Starting Cloudflare Gateway Adblock Update...\n")
    logger.info("🧪 Dry-run mode: %s", "ENABLED — all Cloudflare writes are blocked" if DRY_RUN else "disabled")
    logger.info(f"🆕 Forced refresh (non-destructive): {'YES' if Fresh_Start else 'NO'}")
    logger.info(f"🧬 Check versions: {'ENABLED' if CHECK_VERSIONS else 'DISABLED'}")
    logger.info(f"🏎️ Max concurrent requests: {MAX_CONCURRENT_REQUESTS}")
    logger.info(
        "🧩 List ceiling: %s; warning threshold: %s",
        MAX_GATEWAY_LISTS if MAX_GATEWAY_LISTS else "current account usage (fail-closed)",
        MAX_LISTS_WARNING if MAX_LISTS_WARNING else "ceiling"
    )

    # Cache current rules for version checking from policy descriptions
    ensure_credentials()
    logger.info("📡 Fetching policies and lists for version and health checks...")
    try:
        cached_rules_early = get_all_paginated(f"{base_url}/rules")
        cached_lists_early = get_all_paginated(f"{base_url}/lists")
        logger.info("📋 Fetched %s policies and %s lists", len(cached_rules_early), len(cached_lists_early))
    except Exception as e:
        logger.error("🚫 Could not verify Gateway state; refusing to continue: %s", e)
        sys.exit(1)

    # Load versions from policy descriptions
    cached_versions = load_versions_from_policies(cached_rules_early)
    if cached_versions:
        logger.info(f"💾 Loaded {len(cached_versions)} versions from policy descriptions\n")
    else:
        logger.info("❓ No version info found in policy descriptions (first run or migration)\n")

    # Check which filters need updating
    filters_to_update = []

    logger.info("🔍 Checking blocklist versions...\n")
    for bl in blocklists:
        filter_name = bl['name']
        should_update, current_version, reason = should_update_filter(
            bl, cached_rules_early, cached_lists_early
        )
        
        if should_update:
            logger.info(f"✅ {filter_name}: WILL UPDATE ({reason})")
            filters_to_update.append(bl)
        else:
            logger.info(f"⏭️ {filter_name}: SKIP ({reason})")

    logger.info(f"\n{'='*60}")
    logger.info(f"🆙 Filters to update: {len(filters_to_update)}/{len(blocklists)}")
    logger.info(f"{'='*60}\n")

    if not filters_to_update:
        logger.info("🎉 All filters are up to date! No updates needed.")
        if DRY_RUN:
            write_dry_run_report({
                "schema_version": 1,
                "mode": "dry_run",
                "status": "no_changes",
                "generated_at": datetime.now().astimezone().isoformat(),
                "filters_checked": len(blocklists),
                "filters_requiring_update": 0,
                "safety": {
                    "cloudflare_writes_performed": False,
                    "writes_blocked_at_request_layer": True,
                },
            })
        logger.info("\n✅ Script completed successfully!")
        sys.exit(0)

    # Reuse the already verified snapshot instead of reading both collections twice.
    cached_rules = cached_rules_early
    cached_lists = cached_lists_early
    logger.info(
        "📋 Reusing verified snapshot: %s rules and %s lists",
        len(cached_rules), len(cached_lists)
    )

    # Process filters with async
    stats = {
        "filters_processed": 0,
        "total_domains": 0,
        "lists_created": 0,
        "lists_planned": 0,
        "policies_created": 0,
        "errors": []
    }

    script_start = time.time()

    for bl in filters_to_update:
        try:
            filter_start = time.time()
            result = process_filter_async(bl, cached_lists, cached_rules)
            filter_elapsed = time.time() - filter_start
            
            if result['success']:
                stats["filters_processed"] += 1
                stats["total_domains"] += result.get('domains', 0)
                stats["lists_created"] += result.get('lists_created', 0)
                stats["lists_planned"] += result.get('planned_lists_created', 0)
                stats["policies_created"] += 1
                
                logger.info(f"🏁 Filter completed in {filter_elapsed:.1f}s")
                
                # Refresh cache
                cached_rules = get_all_paginated(f"{base_url}/rules")
                cached_lists = get_all_paginated(f"{base_url}/lists")
            else:
                stats["errors"].append(bl['name'])
                
        except Exception as e:
            logger.error(f"🚫 Failed to process {bl['name']}: {e}", exc_info=True)
            stats["errors"].append(bl['name'])

    script_elapsed = time.time() - script_start


    # Summary
    logger.info(f"\n{'='*60}")
    logger.info("SUMMARY")
    logger.info(f"{'='*60}")
    logger.info(f"🧪 Filters checked: {len(blocklists)}")
    logger.info(
        f"🧪 Filters planned: {stats['filters_processed']}/{len(filters_to_update)}"
        if DRY_RUN else
        f"⬆️ Filters updated: {stats['filters_processed']}/{len(filters_to_update)}"
    )
    logger.info(f"⏭️ Filters skipped: {len(blocklists) - len(filters_to_update)}")
    logger.info(f"🌐 Total domains: {stats['total_domains']:,}")
    if DRY_RUN:
        logger.info(f"🧩 New lists that would be created: {stats['lists_planned']}")
        logger.info(f"🏛️ Policies that would be checked/updated: {stats['policies_created']}")
    else:
        logger.info(f"🧩 New lists created: {stats['lists_created']}")
        logger.info(f"🏛️ Policies created/updated: {stats['policies_created']}")
    logger.info(f"🗃️ Total lists in account: {len(cached_lists)}")
    logger.info(f"\n⏱️  Total script execution time: {script_elapsed:.1f}s")

    if stats['errors']:
        logger.warning(f"\n⚠️ Failed filters ({len(stats['errors'])}): {', '.join(stats['errors'])}")
        sys.exit(1)
    else:
        logger.info("\n✅✅ All filters updated successfully!")
