import unittest
from unittest.mock import Mock, patch

import requests

from cloudflare_api import (
    CloudflareAPIError,
    CloudflareClient,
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
            response = client.request("GET", "/lists")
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
            client.request("POST", "/lists", json={"name": "temporary"})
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
            response = client.request("POST", "/lists", json={"name": "list"})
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
            client.request_json("GET", "/lists")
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
