"""Regression tests for production-safety repairs."""
from __future__ import annotations

import asyncio
import json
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
    class FakeClient:
        def __init__(self, policies=None, lists=None, keep_policy=False, keep_lists=False):
            self.policies = list(policies or [])
            self.lists = list(lists or [])
            self.keep_policy = keep_policy
            self.keep_lists = keep_lists
            self.calls = []
            self.closed = False

        def ensure_credentials(self):
            self.calls.append(("credentials", None))

        def get_all(self, path, **kwargs):
            self.calls.append(("GET", path))
            return list(self.policies if path == "/rules" else self.lists)

        def request_json(self, method, path, **kwargs):
            self.calls.append((method, path))
            if path.startswith("/rules/") and not self.keep_policy:
                self.policies = [
                    item for item in self.policies
                    if str(item.get("id")) != path.rsplit("/", 1)[1]
                ]
            elif path.startswith("/lists/") and not self.keep_lists:
                self.lists = [
                    item for item in self.lists
                    if str(item.get("id")) != path.rsplit("/", 1)[1]
                ]
            return {"success": True}

        def close(self):
            self.closed = True

    def _run(self, client, confirmation):
        import cleanup_gateway

        with patch.dict(os.environ, {"CLEANUP_CONFIRMATION": confirmation}):
            with patch.object(cleanup_gateway.CloudflareClient, "from_env", return_value=client):
                return asyncio.run(cleanup_gateway.main())

    def test_cleanup_stops_before_api_reads_without_exact_confirmation(self):
        import cleanup_gateway

        client = self.FakeClient()
        self.assertFalse(self._run(client, "yes"))
        self.assertFalse(any(call[0] == "GET" for call in client.calls))
        self.assertTrue(client.closed)

    def test_cleanup_with_confirmation_and_empty_inventory_is_safe(self):
        import cleanup_gateway

        client = self.FakeClient()
        self.assertTrue(self._run(client, cleanup_gateway.CLEANUP_CONFIRMATION))
        self.assertIn(("GET", "/rules"), client.calls)
        self.assertIn(("GET", "/lists"), client.calls)
        self.assertTrue(client.closed)

    def test_cleanup_verifies_policy_and_list_deletions(self):
        import cleanup_gateway

        client = self.FakeClient(
            policies=[{
                "id": "policy-id",
                "name": "Hagezi Pro++",
                "description": "Block domains from Hagezi Pro++",
            }],
            lists=[{
                "id": "list-id",
                "name": "Hagezi_Pro++_List_1",
                "description": "Cloudflare-Gateway-Ops managed list",
            }],
        )
        self.assertTrue(self._run(client, cleanup_gateway.CLEANUP_CONFIRMATION))
        self.assertIn(("DELETE", "/rules/policy-id"), client.calls)
        self.assertIn(("DELETE", "/lists/list-id"), client.calls)
        self.assertTrue(client.closed)

    def test_cleanup_fails_when_policy_delete_is_not_visible(self):
        import cleanup_gateway

        client = self.FakeClient(
            policies=[{
                "id": "policy-id",
                "name": "Hagezi Pro++",
                "description": "Block domains from Hagezi Pro++",
            }],
            lists=[{
                "id": "list-id",
                "name": "Hagezi_Pro++_List_1",
                "description": "Cloudflare-Gateway-Ops managed list",
            }],
            keep_policy=True,
        )
        self.assertFalse(self._run(client, cleanup_gateway.CLEANUP_CONFIRMATION))
        self.assertNotIn(("DELETE", "/lists/list-id"), client.calls)
        self.assertTrue(client.closed)

    def test_cleanup_fails_when_list_delete_is_not_visible(self):
        import cleanup_gateway

        client = self.FakeClient(
            policies=[{
                "id": "policy-id",
                "name": "Hagezi Pro++",
                "description": "Block domains from Hagezi Pro++",
            }],
            lists=[{
                "id": "list-id",
                "name": "Hagezi_Pro++_List_1",
                "description": "Cloudflare-Gateway-Ops managed list",
            }],
            keep_lists=True,
        )
        self.assertFalse(self._run(client, cleanup_gateway.CLEANUP_CONFIRMATION))
        self.assertIn(("DELETE", "/lists/list-id"), client.calls)
        self.assertTrue(client.closed)


class AuditDriftChecksTests(unittest.TestCase):
    LIST_ID = "12345678-1234-1234-1234-123456789012"
    EXTRA_ID = "87654321-4321-4321-4321-210987654321"

    def run_audit(self, *, precedence=10000, policy_refs=None, extra_managed=False):
        import gateway_audit

        list_items = [{
            "id": self.LIST_ID,
            "name": "Hagezi_Pro++_List_1",
            "description": "Cloudflare-Gateway-Ops managed list",
            "count": 1,
        }]
        if extra_managed:
            list_items.append({
                "id": self.EXTRA_ID,
                "name": "Hagezi_Pro++_List_2",
                "description": "Cloudflare-Gateway-Ops managed list",
                "count": 1,
            })
        refs = policy_refs if policy_refs is not None else [self.LIST_ID]
        traffic = " or ".join(f"any(dns.domains[*] in ${list_id})" for list_id in refs)
        policy = {
            "id": "policy-id",
            "name": "Hagezi Pro++",
            "description": "Block domains from Hagezi Pro++",
            "enabled": True,
            "action": "block",
            "filters": ["dns"],
            "precedence": precedence,
            "traffic": traffic,
        }

        class FakeClient:
            def __init__(self):
                self.closed = False

            def ensure_credentials(self):
                pass

            def get_all(self, path, **kwargs):
                return [policy] if path == "/rules" else list_items

            def request_json(self, method, path, **kwargs):
                return {"result": {}}

            def close(self):
                self.closed = True

        client = FakeClient()
        with patch.object(gateway_audit.CloudflareClient, "from_env", return_value=client):
            with patch("builtins.print") as output:
                result = gateway_audit.main()
        report = json.loads(output.call_args.args[0])
        self.assertTrue(client.closed)
        return result, report

    def test_correct_precedence_and_exact_managed_references_pass(self):
        result, report = self.run_audit()
        self.assertEqual(result, 0)
        self.assertEqual(report["issues"], [])

    def test_precedence_mismatch_is_reported_as_drift(self):
        result, report = self.run_audit(precedence=5000)
        self.assertEqual(result, 1)
        self.assertTrue(any("precedence" in issue.lower() for issue in report["issues"]))

    def test_unreferenced_managed_list_and_reference_mismatch_are_reported(self):
        result, report = self.run_audit(extra_managed=True)
        self.assertEqual(result, 1)
        self.assertTrue(any("exactly match" in issue for issue in report["issues"]))
        self.assertTrue(any("not referenced" in issue for issue in report["issues"]))


class AuditOrchestrationTests(unittest.TestCase):
    def test_audit_uses_only_read_requests_and_closes_client(self):
        import gateway_audit

        class FakeClient:
            def __init__(self):
                self.calls = []
                self.closed = False

            def ensure_credentials(self):
                self.calls.append(("credentials", None))

            def get_all(self, path, **kwargs):
                self.calls.append(("GET", path))
                return []

            def request_json(self, method, path, **kwargs):
                self.calls.append((method, path))
                return {"result": {}}

            def close(self):
                self.closed = True

        client = FakeClient()
        with patch.object(gateway_audit.CloudflareClient, "from_env", return_value=client):
            with patch("sys.stdout"):
                result = gateway_audit.main()

        self.assertEqual(result, 1)  # Empty test inventory correctly reports missing policy.
        self.assertTrue(client.closed)
        self.assertEqual(
            [call for call in client.calls if call[0] not in {"credentials"}],
            [("GET", "/rules"), ("GET", "/lists"), ("GET", "/logging")],
        )


if __name__ == "__main__":
    unittest.main()
