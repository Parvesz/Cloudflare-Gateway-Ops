"""Regression tests for production-safety repairs."""
from __future__ import annotations

import asyncio
import os
import unittest
from unittest.mock import patch

from cloudflare_api import CloudflareClient, validate_cloudflare_api_url
from gateway_config import GATEWAY_LIST_ID_RE, LIST_PREFIX, POLICY_NAME
from update_gateway import referenced_list_ids, shared_list_ids_to_patch


class AuthenticatedURLSafetyTests(unittest.TestCase):
    def test_relative_cloudflare_path_resolves_to_trusted_api_origin(self):
        client = CloudflareClient("account-id", "test-token")
        self.assertEqual(
            client._url("/rules"),
            "https://api.cloudflare.com/client/v4/accounts/account-id/gateway/rules",
        )

    def test_external_or_untrusted_urls_are_rejected(self):
        client = CloudflareClient("account-id", "test-token")
        invalid_urls = [
            "http://api.cloudflare.com/client/v4/accounts/x",
            "https://evil.example/client/v4/accounts/x",
            "https://api.cloudflare.com.evil.example/client/v4/accounts/x",
            "https://user:pass@api.cloudflare.com/client/v4/accounts/x",
            "https://api.cloudflare.com:444/client/v4/accounts/x",
            "https://api.cloudflare.com/other/path",
        ]
        for url in invalid_urls:
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    client._url(url)

    def test_async_request_url_validator_rejects_external_host(self):
        with self.assertRaises(ValueError):
            validate_cloudflare_api_url("https://example.org/client/v4/accounts/x")


class SharedListProtectionTests(unittest.TestCase):
    def test_only_lists_referenced_by_other_policies_are_blocked(self):
        shared_id = "12345678-1234-1234-1234-123456789012"
        private_id = "87654321-4321-4321-4321-210987654321"
        rules = [
            {"id": "managed", "traffic": f"dns.domains[*] in ${private_id}"},
            {"id": "other", "traffic": f"dns.domains[*] in ${shared_id}"},
        ]
        other_refs = referenced_list_ids(rules, {"managed"})
        self.assertEqual(other_refs, {shared_id})
        self.assertEqual(
            shared_list_ids_to_patch(
                {shared_id: {"append": ["x"], "remove": []},
                 private_id: {"append": [], "remove": ["y"]}},
                other_refs,
            ),
            [shared_id],
        )

    def test_uuid_pattern_accepts_only_canonical_uuid_shape(self):
        valid = "12345678-1234-1234-1234-123456789012"
        invalid = "12345678-1234-1234-1234-12345678901"
        self.assertEqual(GATEWAY_LIST_ID_RE.findall(f"${valid}"), [valid])
        self.assertEqual(GATEWAY_LIST_ID_RE.findall(f"${invalid}"), [])
        self.assertEqual(POLICY_NAME, "Hagezi Pro++")
        self.assertEqual(LIST_PREFIX, "Hagezi_Pro++_List_")


class CleanupConfirmationTests(unittest.TestCase):
    def test_cleanup_stops_before_api_reads_without_exact_confirmation(self):
        import cleanup_gateway

        with patch.dict(os.environ, {"CLEANUP_CONFIRMATION": "yes"}):
            with patch.object(cleanup_gateway, "ensure_credentials"):
                with patch.object(cleanup_gateway, "get_all_paginated") as fetch:
                    self.assertFalse(asyncio.run(cleanup_gateway.main()))
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
