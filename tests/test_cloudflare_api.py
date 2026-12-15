import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import requests

from cloudflare_api import (
    CloudflareAPIError,
    CloudflareClient,
    async_api_request,
    paginate_collection,
    parse_response,
)


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {"success": True, "result": []}
        self.headers = headers or {}
        self.text = str(self._payload)

    def json(self):
        return self._payload


class SharedClientTests(unittest.TestCase):
    def test_client_sets_bearer_authentication(self):
        client = CloudflareClient("account-id", "secret-token")
        self.assertEqual(
            client.session.headers["Authorization"],
            "Bearer secret-token",
        )
        self.assertIn("/accounts/account-id/gateway", client.base_url)

    def test_get_retries_after_rate_limit(self):
        session = Mock()
        session.headers = Mock()
        session.request.side_effect = [
            FakeResponse(429, {"success": False}, {"Retry-After": "0"}),
            FakeResponse(200, {"success": True, "result": []}),
        ]
        client = CloudflareClient(
            "account-id", "token", session=session, max_retries=2
        )
        with patch("cloudflare_api.time.sleep"):
            response = client.request("GET", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session.request.call_count, 2)

    def test_ambiguous_post_timeout_is_not_retried_by_default(self):
        session = Mock()
        session.headers = Mock()
        session.request.side_effect = requests.Timeout("ambiguous write")
        client = CloudflareClient(
            "account-id", "token", session=session, max_retries=3
        )
        with self.assertRaises(requests.Timeout):
            client.request("POST", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists", json={"name": "temporary"})
        self.assertEqual(session.request.call_count, 1)

    def test_legacy_updater_can_explicitly_retry_writes(self):
        session = Mock()
        session.headers = Mock()
        session.request.side_effect = [
            requests.Timeout("transient"),
            FakeResponse(200, {"success": True, "result": {"id": "list-id"}}),
        ]
        client = CloudflareClient(
            "account-id",
            "token",
            session=session,
            max_retries=2,
            retry_writes=True,
        )
        with patch("cloudflare_api.time.sleep"):
            response = client.request("POST", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists", json={"name": "list"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session.request.call_count, 2)

    def test_request_json_raises_typed_error_for_cloudflare_failure(self):
        session = Mock()
        session.headers = Mock()
        session.request.return_value = FakeResponse(
            400,
            {
                "success": False,
                "errors": [{"code": 10000, "message": "Invalid request"}],
            },
        )
        client = CloudflareClient("account-id", "token", session=session, max_retries=1)
        with self.assertRaises(CloudflareAPIError) as caught:
            client.request_json("GET", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists")
        self.assertEqual(caught.exception.status, 400)
        self.assertIn("Invalid request", str(caught.exception))

    def test_parse_response_rejects_non_json_or_non_object_data(self):
        response = Mock()
        response.status_code = 200
        response.json.side_effect = ValueError("not json")
        with self.assertRaisesRegex(RuntimeError, "non-JSON"):
            parse_response(response)
        response.json.side_effect = None
        response.json.return_value = ["not", "an", "object"]
        with self.assertRaisesRegex(RuntimeError, "invalid JSON object"):
            parse_response(response)



class FakeAsyncResponse:
    def __init__(self, status, payload=None, headers=None):
        self.status = status
        self._payload = payload or {"success": True, "result": []}
        self.headers = headers or {}

    async def json(self, content_type=None):
        return self._payload


class FakeAsyncRequestContext:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, exc_type, exc, tb):
        return False


class FakeAsyncSession:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.calls = []
        self.call_times = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        self.call_times.append(time.monotonic())
        item = next(self.responses)
        if isinstance(item, BaseException):
            raise item
        return FakeAsyncRequestContext(item)


class AsyncRetrySafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_write_timeout_is_not_retried(self):
        session = FakeAsyncSession([
            aiohttp.ClientError("connection lost after request"),
            FakeAsyncResponse(200),
        ])
        with patch("cloudflare_api.asyncio.sleep") as sleep:
            with self.assertRaisesRegex(RuntimeError, "write may already have succeeded"):
                await async_api_request(
                    session, "POST", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists", {"name": "probe"}, retries=3
                )
        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_awaited()

    async def test_read_only_timeout_is_retried(self):
        session = FakeAsyncSession([
            aiohttp.ClientError("temporary read failure"),
            FakeAsyncResponse(200),
        ])
        with patch("cloudflare_api.asyncio.sleep") as sleep:
            result = await async_api_request(
                session, "GET", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists", retries=2, backoff_factor=0
            )
        self.assertEqual(result["status"], 200)
        self.assertEqual(len(session.calls), 2)
        self.assertGreaterEqual(sleep.await_count, 1)

    async def test_write_server_error_is_not_retried(self):
        session = FakeAsyncSession([
            FakeAsyncResponse(500, {"success": False, "errors": [{"message": "server error"}]}),
            FakeAsyncResponse(200),
        ])
        with patch("cloudflare_api.asyncio.sleep") as sleep:
            result = await async_api_request(
                session, "PATCH", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists/list-id", {"append": []}, retries=3
            )
        self.assertEqual(result["status"], 500)
        self.assertEqual(len(session.calls), 1)
        sleep.assert_not_awaited()

    async def test_rate_limited_write_may_retry_after_explicit_429(self):
        session = FakeAsyncSession([
            FakeAsyncResponse(429, {"success": False}, {"Retry-After": "0"}),
            FakeAsyncResponse(200),
        ])
        with patch("cloudflare_api.asyncio.sleep") as sleep:
            result = await async_api_request(
                session, "POST", "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists", {"name": "probe"}, retries=2, write_min_interval=0
            )
        self.assertEqual(result["status"], 200)
        self.assertEqual(len(session.calls), 2)
        sleep.assert_awaited_once()
 
    async def test_writes_are_spaced_even_when_called_sequentially(self):
        session = FakeAsyncSession([FakeAsyncResponse(200), FakeAsyncResponse(200)])
        url = "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists"
        await async_api_request(session, "PATCH", url, {"append": []}, retries=1, write_min_interval=0.03)
        await async_api_request(session, "PATCH", url, {"append": []}, retries=1, write_min_interval=0.03)
        self.assertEqual(len(session.calls), 2)
        self.assertGreaterEqual(session.call_times[1] - session.call_times[0], 0.02)

    async def test_read_only_calls_do_not_use_write_pacing(self):
        session = FakeAsyncSession([FakeAsyncResponse(200), FakeAsyncResponse(200)])
        url = "https://api.cloudflare.com/client/v4/accounts/test-account/gateway/lists"
        with patch("cloudflare_api._pace_async_write", new_callable=AsyncMock) as pace:
            await async_api_request(session, "GET", url, retries=1, write_min_interval=0.5)
            await async_api_request(session, "GET", url, retries=1, write_min_interval=0.5)
        self.assertEqual(len(session.calls), 2)
        pace.assert_not_awaited()


class SharedPaginationTests(unittest.TestCase):
    def test_deduplicates_overlap_across_real_pages(self):
        pages = {
            1: {
                "success": True,
                "result": [{"id": "one"}, {"id": "two"}],
                "result_info": {"total_count": 3, "per_page": 2},
            },
            2: {
                "success": True,
                "result": [{"id": "two"}, {"id": "three"}],
                "result_info": {"total_count": 3, "per_page": 2},
            },
        }
        result = paginate_collection("lists", lambda page: pages[page], per_page=2)
        self.assertEqual([row["id"] for row in result], ["one", "two", "three"])

    def test_stops_when_gateway_ignores_page_parameter(self):
        collection = [{"id": "a"}, {"id": "b"}]
        calls = []
        result = paginate_collection(
            "lists",
            lambda page: calls.append(page) or {"success": True, "result": collection},
            per_page=2,
        )
        self.assertEqual(result, collection)
        self.assertEqual(calls, [1, 2])

    def test_repeated_page_with_missing_records_fails_closed(self):
        page = {
            "success": True,
            "result": [{"id": "one"}, {"id": "two"}],
            "result_info": {"total_count": 4},
        }
        with self.assertRaisesRegex(RuntimeError, "Repeated page"):
            paginate_collection("lists", lambda _: page, per_page=2)

    def test_hard_page_limit_prevents_incomplete_snapshot(self):
        def fetch(page):
            return {"success": True, "result": [{"id": str(page)}]}

        with self.assertRaisesRegex(RuntimeError, "2-page safety cap"):
            paginate_collection("lists", fetch, per_page=1, max_pages=2)

    def test_rejects_invalid_collection_shape(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid collection response"):
            paginate_collection("lists", lambda _: {"success": True, "result": None})


if __name__ == "__main__":
    unittest.main()
