"""Shared Cloudflare API client for Gateway maintenance tools.

This module centralizes authentication, bounded retries, response validation,
and defensive pagination. It deliberately does not retry ambiguous write requests
by default; callers must explicitly opt in when their operation is safe to retry.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Callable
from weakref import WeakKeyDictionary
from urllib.parse import urlsplit

import aiohttp
import requests

API_ROOT = "https://api.cloudflare.com/client/v4"
DEFAULT_TIMEOUT = 30
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = 5
DEFAULT_MAX_RETRY_DELAY = 60
DEFAULT_MAX_PAGES = 100
DEFAULT_PER_PAGE = 100

LOG = logging.getLogger("cloudflare-api")


def validate_cloudflare_api_url(url: str) -> str:
    """Reject URLs that could send the Cloudflare bearer token off-site."""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != "api.cloudflare.com"
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or not parsed.path.startswith("/client/v4/")
        or parsed.fragment
    ):
        raise ValueError(
            "Authenticated Cloudflare requests must use "
            "https://api.cloudflare.com/client/v4/ URLs only."
        )
    return url


class CloudflareAPIError(RuntimeError):
    """Cloudflare returned an HTTP error or success=false payload."""

    def __init__(
        self,
        status: int,
        errors: list[dict[str, Any]] | None = None,
        *,
        message: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self.status = status
        self.errors = errors or []
        self.payload = payload or {}
        detail = "; ".join(
            f"{item.get('code', '?')}: {item.get('message', 'unknown error')}"
            for item in self.errors
        ) or "no error details returned"
        super().__init__(message or f"Cloudflare API returned HTTP {status}: {detail}")


def bounded_retry_delay(
    retry_after: str | None,
    fallback: int,
    max_delay: int = DEFAULT_MAX_RETRY_DELAY,
) -> int:
    """Parse Retry-After and cap it so a workflow cannot sleep indefinitely."""
    try:
        requested = int(retry_after) if retry_after is not None else fallback
    except (TypeError, ValueError):
        requested = fallback
    return min(max(requested, 0), max_delay)


def parse_response(response: requests.Response, action: str = "API request") -> dict[str, Any]:
    """Decode and validate a Cloudflare JSON response."""
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(
            f"Cloudflare returned non-JSON data during {action} "
            f"(HTTP {response.status_code})."
        ) from exc

    if not isinstance(payload, dict):
        raise RuntimeError(
            f"Cloudflare returned an invalid JSON object during {action} "
            f"(HTTP {response.status_code})."
        )

    if response.status_code >= 400 or payload.get("success") is not True:
        errors = payload.get("errors") or []
        if not isinstance(errors, list):
            errors = [{"message": str(errors)}]
        raise CloudflareAPIError(
            response.status_code,
            errors,
            message=f"Cloudflare API failed during {action}: "
                    f"HTTP {response.status_code}; {errors}",
            payload=payload,
        )
    return payload


def paginate_collection(
    endpoint: str,
    fetch_page: Callable[[int], dict[str, Any]],
    *,
    per_page: int = DEFAULT_PER_PAGE,
    max_pages: int = DEFAULT_MAX_PAGES,
    delay: float = 0,
    item_id_key: str = "id",
    logger: logging.Logger | None = None,
) -> list[dict[str, Any]]:
    """Fetch a full collection with bounded, overlap-safe pagination.

    Gateway may ignore page parameters and omit result_info. Repeated page
    detection avoids an infinite loop; an explicit incomplete total fails closed.
    Overlapping items are deduplicated by ID (or canonical JSON when no ID exists).
    """
    if per_page < 1:
        raise ValueError("per_page must be at least 1.")
    if max_pages < 1:
        raise ValueError("max_pages must be at least 1.")

    output: list[dict[str, Any]] = []
    seen_item_keys: set[tuple[str, str]] = set()
    seen_page_signatures: set[str] = set()
    log = logger or LOG

    for page in range(1, max_pages + 1):
        payload = fetch_page(page)
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), list):
            raise RuntimeError(f"Invalid collection response from {endpoint} page {page}.")

        items = payload["result"]
        if not items:
            break

        signature = json.dumps(items, sort_keys=True, separators=(",", ":"))
        info = payload.get("result_info") or {}
        total_count = info.get("total_count")
        total_pages = info.get("total_pages")

        if signature in seen_page_signatures:
            incomplete_total = total_count is not None and len(output) < int(total_count)
            incomplete_pages = total_pages is not None and page <= int(total_pages)
            if incomplete_total or incomplete_pages:
                expected = (
                    f"{total_count} records" if total_count is not None
                    else f"{total_pages} pages"
                )
                raise RuntimeError(
                    f"Repeated page {page} from {endpoint} before all "
                    f"{expected} were retrieved ({len(output)} unique records)."
                )
            log.warning(
                "%s returned a repeated page %s; stopping after the first complete "
                "response because page parameters may be ignored.",
                endpoint, page,
            )
            break
        seen_page_signatures.add(signature)

        for item in items:
            if not isinstance(item, dict):
                raise RuntimeError(f"Invalid item in {endpoint} page {page}.")
            item_id = item.get(item_id_key)
            if item_id is not None:
                key = ("id", str(item_id))
            else:
                key = ("json", json.dumps(item, sort_keys=True, separators=(",", ":")))
            if key not in seen_item_keys:
                seen_item_keys.add(key)
                output.append(item)

        if total_count is not None and len(output) >= int(total_count):
            break
        if total_pages is not None and page >= int(total_pages):
            if total_count is not None and len(output) < int(total_count):
                raise RuntimeError(
                    f"Incomplete pagination for {endpoint}: retrieved {len(output)} "
                    f"records but total_count is {total_count} after {total_pages} pages."
                )
            break
        if total_count is None and total_pages is None and len(items) < per_page:
            break

        if page < max_pages and delay > 0:
            time.sleep(delay)
    else:
        raise RuntimeError(
            f"Pagination exceeded MAX_PAGINATION_PAGES={max_pages} "
            f"({max_pages}-page safety cap) for {endpoint}; refusing to trust "
            "a potentially incomplete snapshot."
        )

    return output


class CloudflareClient:
    """Authenticated Cloudflare Gateway client shared by all repository scripts."""

    def __init__(
        self,
        account_id: str,
        api_token: str,
        *,
        timeout: int | float | tuple[int, int] = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_RETRIES,
        backoff_factor: int = DEFAULT_BACKOFF,
        max_retry_delay: int = DEFAULT_MAX_RETRY_DELAY,
        retry_writes: bool = False,
        session: requests.Session | None = None,
    ) -> None:
        self.account_id = account_id.strip()
        self.api_token = api_token.strip()
        self.timeout = timeout
        self.max_retries = max(1, max_retries)
        self.backoff_factor = max(0, backoff_factor)
        self.max_retry_delay = max(0, max_retry_delay)
        self.retry_writes = retry_writes

        self.base_url = f"{API_ROOT}/accounts/{self.account_id}/gateway"
        self.session = session or requests.Session()
        if self.api_token:
            self.session.headers.update({
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
            })

    @classmethod
    def from_env(cls, **kwargs: Any) -> "CloudflareClient":
        return cls(
            os.environ.get("CLOUDFLARE_ACCOUNT_ID", ""),
            os.environ.get("CLOUDFLARE_API_TOKEN", ""),
            **kwargs,
        )

    def ensure_credentials(self) -> None:
        if not self.account_id or not self.api_token:
            raise RuntimeError(
                "Missing CLOUDFLARE_ACCOUNT_ID or CLOUDFLARE_API_TOKEN."
            )

    def _url(self, path_or_url: str) -> str:
        if path_or_url.startswith(("https://", "http://")):
            return validate_cloudflare_api_url(path_or_url)
        relative = path_or_url if path_or_url.startswith("/") else f"/{path_or_url}"
        return validate_cloudflare_api_url(self.base_url + relative)

    def request(
        self,
        method: str,
        path_or_url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: int | float | tuple[int, int] | None = None,
        retries: int | None = None,
        backoff_factor: int | None = None,
        retry_writes: bool | None = None,
    ) -> requests.Response:
        """Send a request and return the raw response for legacy callers.

        GET is retried automatically. Retrying writes after transport/5xx failures
        is opt-in because the remote operation may have succeeded despite a timeout.
        HTTP 429 is retried because Cloudflare explicitly rejected the request.
        """
        self.ensure_credentials()
        verb = method.upper()
        attempts = max(1, retries if retries is not None else self.max_retries)
        backoff = self.backoff_factor if backoff_factor is None else max(0, backoff_factor)
        should_retry_writes = self.retry_writes if retry_writes is None else retry_writes
        safe_to_retry = verb in {"GET", "HEAD", "OPTIONS"} or should_retry_writes
        url = self._url(path_or_url)
        last_exception: Exception | None = None

        for attempt in range(1, attempts + 1):
            try:
                response = self.session.request(
                    verb,
                    url,
                    json=json,
                    params=params,
                    timeout=self.timeout if timeout is None else timeout,
                )
                if response.status_code == 429:
                    if attempt < attempts:
                        wait = bounded_retry_delay(
                            response.headers.get("Retry-After"),
                            backoff * (2 ** (attempt - 1)),
                            self.max_retry_delay,
                        )
                        LOG.warning("Cloudflare rate limited %s; retrying in %ss.", verb, wait)
                        time.sleep(wait)
                        continue
                    return response

                if response.status_code >= 500 and attempt < attempts and safe_to_retry:
                    wait = min(backoff * (2 ** (attempt - 1)), self.max_retry_delay)
                    LOG.warning(
                        "Cloudflare returned HTTP %s for %s; retrying in %ss.",
                        response.status_code, verb, wait,
                    )
                    time.sleep(wait)
                    continue
                return response

            except requests.RequestException as exc:
                last_exception = exc
                if attempt >= attempts or not safe_to_retry:
                    raise
                wait = min(backoff * (2 ** (attempt - 1)), self.max_retry_delay)
                LOG.warning("Cloudflare request failed (%s); retrying in %ss.", exc, wait)
                time.sleep(wait)

        if last_exception:
            raise last_exception
        raise RuntimeError(f"Unexpected retry state for {verb} {url}.")

    def request_json(
        self,
        method: str,
        path_or_url: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        action: str | None = None,
        timeout: int | float | tuple[int, int] | None = None,
        retries: int | None = None,
        retry_writes: bool | None = None,
    ) -> dict[str, Any]:
        response = self.request(
            method,
            path_or_url,
            json=json,
            params=params,
            timeout=timeout,
            retries=retries,
            retry_writes=retry_writes,
        )
        return parse_response(response, action or f"{method.upper()} {path_or_url}")

    def get_all(
        self,
        path: str,
        *,
        per_page: int = DEFAULT_PER_PAGE,
        max_pages: int = DEFAULT_MAX_PAGES,
        delay: float = 0,
    ) -> list[dict[str, Any]]:
        def fetch_page(page: int) -> dict[str, Any]:
            return self.request_json(
                "GET", path,
                params={"page": page, "per_page": per_page},
                action=f"reading {path} page {page}",
            )

        return paginate_collection(
            path,
            fetch_page,
            per_page=per_page,
            max_pages=max_pages,
            delay=delay,
        )

    def close(self) -> None:
        self.session.close()


# One pacing lock per event loop. Weak keys avoid retaining closed asyncio.run() loops.
_ASYNC_WRITE_PACERS: WeakKeyDictionary[Any, tuple[asyncio.Lock, float]] = WeakKeyDictionary()


async def _pace_async_write(minimum_interval: float) -> None:
    """Serialize asynchronous writes and enforce a minimum start-to-start interval."""
    if minimum_interval <= 0:
        return
    loop = asyncio.get_running_loop()
    state = _ASYNC_WRITE_PACERS.get(loop)
    if state is None:
        state = (asyncio.Lock(), 0.0)
        _ASYNC_WRITE_PACERS[loop] = state

    lock = state[0]
    async with lock:
        _, last_started = _ASYNC_WRITE_PACERS[loop]
        wait_for = minimum_interval - (loop.time() - last_started)
        if wait_for > 0:
            await asyncio.sleep(wait_for)
        _ASYNC_WRITE_PACERS[loop] = (lock, loop.time())


async def async_api_request(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    data: dict[str, Any] | None = None,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    backoff_factor: int = DEFAULT_BACKOFF,
    max_retry_delay: int = DEFAULT_MAX_RETRY_DELAY,
    write_min_interval: float = 1.0,
) -> dict[str, Any]:
    """Send an async request without blindly retrying ambiguous writes.

    Read-only requests may retry transient transport and server failures.
    HTTP 429 responses may retry for any method because Cloudflare explicitly
    rejected the request. Writes are never retried after transport errors or
    5xx responses: the server may already have applied the operation.
    """
    validate_cloudflare_api_url(url)
    verb = method.upper()
    safe_to_retry = verb in {"GET", "HEAD", "OPTIONS"}
    attempts = max(1, retries)
    if write_min_interval < 0:
        raise ValueError("write_min_interval cannot be negative.")

    for attempt in range(1, attempts + 1):
        try:
            if not safe_to_retry:
                await _pace_async_write(write_min_interval)
            kwargs: dict[str, Any] = {"timeout": aiohttp.ClientTimeout(total=timeout)}
            if data is not None:
                kwargs["json"] = data
            async with session.request(verb, url, **kwargs) as response:
                if response.status == 429 and attempt < attempts:
                    delay = bounded_retry_delay(
                        response.headers.get("Retry-After"),
                        backoff_factor * (2 ** (attempt - 1)),
                        max_retry_delay,
                    )
                    LOG.warning("Cloudflare rate limited async %s; retrying in %ss.", verb, delay)
                    await asyncio.sleep(delay)
                    continue

                if (
                    response.status >= 500
                    and attempt < attempts
                    and safe_to_retry
                ):
                    delay = min(backoff_factor * (2 ** (attempt - 1)), max_retry_delay)
                    LOG.warning(
                        "Cloudflare returned HTTP %s for async %s; retrying in %ss.",
                        response.status, verb, delay,
                    )
                    await asyncio.sleep(delay)
                    continue

                body = await response.json(content_type=None)
                if not isinstance(body, dict):
                    raise RuntimeError(
                        f"Cloudflare returned invalid JSON for async {verb} {url}."
                    )
                return {"status": response.status, "data": body}

        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            if not safe_to_retry or attempt >= attempts:
                if not safe_to_retry:
                    reason = "not retried because the write may already have succeeded"
                else:
                    reason = f"failed after {attempts} read-only attempt(s)"
                raise RuntimeError(
                    f"Async {verb} request {reason}: {exc}"
                ) from exc
            delay = min(backoff_factor * (2 ** (attempt - 1)), max_retry_delay)
            await asyncio.sleep(delay)

    raise RuntimeError(f"Unexpected async retry state for {verb} {url}.")
