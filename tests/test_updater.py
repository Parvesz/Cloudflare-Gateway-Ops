import asyncio
import os
import unittest
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("CLOUDFLARE_API_TOKEN", "unit-test-token")
os.environ.setdefault("CLOUDFLARE_ACCOUNT_ID", "00000000000000000000000000000000")

import update_gateway as updater


class EnvironmentConfigTests(unittest.TestCase):
    def test_integer_environment_validation(self):
        self.assertEqual(updater._env_int("UNIT_TEST_INTEGER", 7, minimum=1), 7)
        os.environ["UNIT_TEST_INTEGER"] = "not-an-int"
        try:
            with self.assertRaisesRegex(ValueError, "UNIT_TEST_INTEGER must be an integer"):
                updater._env_int("UNIT_TEST_INTEGER", 7)
        finally:
            os.environ.pop("UNIT_TEST_INTEGER", None)

    def test_float_environment_range_validation(self):
        os.environ["UNIT_TEST_FLOAT"] = "101"
        try:
            with self.assertRaisesRegex(ValueError, "must be at most 100"):
                updater._env_float("UNIT_TEST_FLOAT", 50, minimum=0, maximum=100)
        finally:
            os.environ.pop("UNIT_TEST_FLOAT", None)

    def test_float_environment_rejects_non_finite_values(self):
        for raw in ("nan", "inf", "-inf"):
            os.environ["UNIT_TEST_FLOAT"] = raw
            try:
                with self.subTest(raw=raw):
                    with self.assertRaisesRegex(ValueError, "must be a finite number"):
                        updater._env_float("UNIT_TEST_FLOAT", 50, minimum=0, maximum=100)
            finally:
                os.environ.pop("UNIT_TEST_FLOAT", None)

    def test_boolean_environment_requires_explicit_value(self):
        os.environ["UNIT_TEST_BOOL"] = "yes"
        try:
            with self.assertRaisesRegex(ValueError, "must be 'true' or 'false'"):
                updater._env_bool("UNIT_TEST_BOOL", False)
        finally:
            os.environ.pop("UNIT_TEST_BOOL", None)

    def test_retry_after_is_capped_and_invalid_values_fall_back(self):
        self.assertEqual(updater.bounded_retry_delay("999999", 5), updater.MAX_RETRY_DELAY_SECONDS)
        self.assertEqual(updater.bounded_retry_delay("-10", 5), 0)
        self.assertEqual(updater.bounded_retry_delay("invalid", 5), 5)
        self.assertEqual(updater.bounded_retry_delay(None, 5), 5)



class AmbiguousListPatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_ambiguous_patch_is_verified_when_all_changes_are_present(self):
        async def fake_request(session, method, url, data=None, **kwargs):
            if method == "PATCH":
                raise RuntimeError("write response was lost")
            return {
                "status": 200,
                "data": {
                    "success": True,
                    "result": [
                        {"value": "kept.example"},
                        {"value": "added.example"},
                    ],
                    "result_info": {"total_count": 2},
                },
            }

        with patch.object(updater, "async_api_request", side_effect=fake_request):
            result = await updater.async_patch_list(
                object(),
                asyncio.Semaphore(1),
                "list-id",
                "Hagezi_Pro++_List_1",
                ["removed.example"],
                ["added.example"],
            )

        self.assertIs(result, True)

    async def test_ambiguous_partial_patch_is_marked_for_rollback(self):
        async def fake_request(session, method, url, data=None, **kwargs):
            if method == "PATCH":
                raise RuntimeError("write response was lost")
            return {
                "status": 200,
                "data": {
                    "success": True,
                    "result": [
                        {"value": "kept.example"},
                        {"value": "added.example"},
                        {"value": "removed.example"},
                    ],
                    "result_info": {"total_count": 3},
                },
            }

        with patch.object(updater, "async_api_request", side_effect=fake_request):
            result = await updater.async_patch_list(
                object(),
                asyncio.Semaphore(1),
                "list-id",
                "Hagezi_Pro++_List_1",
                ["removed.example"],
                ["added.example"],
            )

        self.assertIsNone(result)


class AutoApplyConfigurationTests(unittest.TestCase):
    def test_auto_apply_after_dry_run_is_opt_in(self):
        self.assertFalse(updater._env_bool("AUTO_APPLY_AFTER_DRY_RUN", False))
        os.environ["AUTO_APPLY_AFTER_DRY_RUN"] = "true"
        try:
            self.assertTrue(updater._env_bool("AUTO_APPLY_AFTER_DRY_RUN", False))
        finally:
            os.environ.pop("AUTO_APPLY_AFTER_DRY_RUN", None)


class RequestSafetyTests(unittest.TestCase):
    def test_dry_run_blocks_sync_writes_before_the_client_is_called(self):
        with patch.object(updater, "DRY_RUN", True):
            with patch.object(updater.cloudflare_client, "request") as request:
                with self.assertRaisesRegex(RuntimeError, "blocked by DRY_RUN"):
                    updater.api_request(
                        "POST",
                        "https://example.test/gateway/lists",
                        {"name": "must-not-be-created"},
                    )
        request.assert_not_called()

    def test_dry_run_allows_sync_reads(self):
        response = Mock()
        with patch.object(updater, "DRY_RUN", True):
            with patch.object(
                updater.cloudflare_client, "request", return_value=response
            ) as request:
                self.assertIs(
                    updater.api_request("GET", "https://example.test/gateway/lists"),
                    response,
                )
        self.assertEqual(request.call_args.args[0], "GET")

    def test_updater_does_not_retry_ambiguous_write_requests(self):
        self.assertFalse(updater.cloudflare_client.retry_writes)
        with patch.object(
            updater.cloudflare_client, "request", return_value=Mock()
        ) as request:
            updater.api_request(
                "POST",
                "https://example.test/lists",
                {"name": "probe"},
                retries=2,
            )
        self.assertFalse(request.call_args.kwargs["retry_writes"])


class AsyncSessionReuseTests(unittest.TestCase):
    def test_session_is_reused_across_async_phases_and_closed(self):
        updater.close_async_runtime()
        self.addCleanup(updater.close_async_runtime)

        async def session_identity():
            async with updater.shared_client_session(headers=updater.headers) as client:
                return id(client)

        first = updater._run_async(session_identity())
        runtime = updater._ASYNC_RUNTIME
        second = updater._run_async(session_identity())

        self.assertEqual(first, second)
        self.assertFalse(runtime.session.closed)
        updater.close_async_runtime()
        self.assertTrue(runtime.session.closed)


class AsyncDryRunSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def test_dry_run_blocks_async_writes_before_the_helper_is_called(self):
        with patch.object(updater, "DRY_RUN", True):
            with patch.object(
                updater, "shared_async_api_request", new_callable=AsyncMock
            ) as request:
                with self.assertRaisesRegex(RuntimeError, "blocked by DRY_RUN"):
                    await updater.async_api_request(
                        object(),
                        "DELETE",
                        "https://example.test/gateway/lists/list-id",
                    )
        request.assert_not_awaited()

    async def test_dry_run_allows_async_reads(self):
        expected = {"status": 200, "data": {"success": True, "result": []}}
        with patch.object(updater, "DRY_RUN", True):
            with patch.object(
                updater, "shared_async_api_request", new_callable=AsyncMock,
                return_value=expected,
            ) as request:
                result = await updater.async_api_request(
                    object(), "GET", "https://example.test/gateway/lists"
                )
        self.assertEqual(result, expected)
        self.assertEqual(request.call_args.args[1], "GET")


class DomainParserTests(unittest.TestCase):
    def test_normalizes_case_and_trailing_dot(self):
        domains, version = updater.parse_blocklist(
            "# Version: 2026.12.04\nExample.COM\nexample.com.\nnot a domain\n"
        )
        self.assertEqual(domains, {"example.com"})
        self.assertEqual(version, "2026.12.04")

    def test_enforces_dns_label_and_total_name_lengths(self):
        valid_label = "a" * 63
        invalid_label = "a" * 64
        self.assertTrue(updater.is_valid_domain(f"{valid_label}.example"))
        self.assertFalse(updater.is_valid_domain(f"{invalid_label}.example"))
        self.assertFalse(updater.is_valid_domain("bad_label.example"))
        self.assertFalse(updater.is_valid_domain("-bad.example"))
        self.assertFalse(updater.is_valid_domain("bad-.example"))

    def test_rejects_empty_or_small_source(self):
        with self.assertRaises(ValueError):
            updater.validate_blocklist_size(set(), 0, minimum_domain_count=1)
        with self.assertRaises(ValueError):
            updater.validate_blocklist_size(
                {"one.example"}, 0, minimum_domain_count=2
            )

    def test_large_shrink_requires_explicit_override(self):
        with self.assertRaises(ValueError):
            updater.validate_blocklist_size(
                {"one.example"},
                100,
                minimum_domain_count=1,
                max_shrink_percent=50,
                allow_large_shrink=False,
            )
        updater.validate_blocklist_size(
            {"one.example"},
            100,
            minimum_domain_count=1,
            max_shrink_percent=50,
            allow_large_shrink=True,
        )


class DuplicateRemoteDomainTests(unittest.TestCase):
    def test_duplicate_domain_across_managed_lists_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "Duplicate domains"):
            updater.build_remote_domain_map({
                "list-one": ["shared.example", "one.example"],
                "list-two": ["shared.example", "two.example"],
            })

    def test_domains_in_separate_lists_map_without_duplicates(self):
        self.assertEqual(
            updater.build_remote_domain_map({
                "list-one": ["one.example"],
                "list-two": ["two.example"],
            }),
            {"one.example": "list-one", "two.example": "list-two"},
        )


class OwnershipTests(unittest.TestCase):
    def test_recognizes_legacy_and_new_lists(self):
        self.assertTrue(updater.is_managed_list(
            {
                "name": "Hagezi_Pro++_List_1",
                "description": "Hagezi Pro++ Chunk 1/246",
            },
            "Hagezi Pro++",
        ))
        self.assertTrue(updater.is_managed_list(
            {
                "name": "Hagezi_Pro++_List_2",
                "description": "Cloudflare-Gateway-Adblock-Updater; Hagezi Pro++ Chunk 2/246",
            },
            "Hagezi Pro++",
        ))
        self.assertTrue(updater.is_managed_list(
            {
                "name": "Hagezi_Pro++_List_4",
                "description": "Cloudflare-Gateway-Ops; Hagezi Pro++ Chunk 4/246",
            },
            "Hagezi Pro++",
        ))
        self.assertFalse(updater.is_managed_list(
            {
                "name": "Hagezi_Pro++_List_3",
                "description": "Created manually",
            },
            "Hagezi Pro++",
        ))

    def test_reconciles_only_new_expected_project_lists(self):
        initial = [
            {
                "id": "old-id",
                "name": "Hagezi_Pro++_List_4",
                "description": "Cloudflare-Gateway-Ops; Hagezi Pro++ Chunk 4/246",
            }
        ]
        current = initial + [
            {
                "id": "new-id",
                "name": "Hagezi_Pro++_List_5",
                "description": "Cloudflare-Gateway-Ops; Hagezi Pro++ Chunk 5/250",
            },
            {
                "id": "manual-id",
                "name": "Hagezi_Pro++_List_6",
                "description": "Created manually",
            },
            {
                "id": "unexpected-id",
                "name": "Hagezi_Pro++_List_99",
                "description": "Cloudflare-Gateway-Ops; Hagezi Pro++ Chunk 99/250",
            },
        ]

        found = updater.find_newly_created_managed_lists(
            initial,
            current,
            ["Hagezi_Pro++_List_5", "Hagezi_Pro++_List_6"],
            "Hagezi Pro++",
        )

        self.assertEqual([item["id"] for item in found], ["new-id"])

    def test_policy_ownership_is_exact(self):
        self.assertTrue(updater.is_managed_policy(
            {
                "name": "Hagezi Pro++",
                "description": "Block domains from Hagezi Pro++ (246 lists, 245753 domains)",
            },
            "Hagezi Pro++",
        ))
        self.assertFalse(updater.is_managed_policy(
            {
                "name": "Hagezi Pro++",
                "description": "Personal policy",
            },
            "Hagezi Pro++",
        ))
        self.assertFalse(updater.is_managed_policy(
            {
                "name": "Block - Gambling",
                "description": "Cloudflare-Gateway-Adblock-Updater",
            },
            "Hagezi Pro++",
        ))


class PolicyHealthTests(unittest.TestCase):
    def test_detects_policy_drift(self):
        list_id = "12345678-1234-1234-1234-123456789012"
        policy = {
            "name": "Hagezi Pro++",
            "action": "block",
            "enabled": True,
            "filters": ["dns"],
            "precedence": 10000,
            "traffic": "any(dns.domains[*] in $12345678-1234-1234-1234-123456789012)",
        }
        self.assertEqual(
            updater.policy_health_issues(
                policy, "Hagezi Pro++", [list_id], 10000
            ),
            [],
        )

        policy["enabled"] = False
        issues = updater.policy_health_issues(
            policy, "Hagezi Pro++", [list_id], 10000
        )
        self.assertIn("policy is disabled", issues)

    def test_policy_write_response_must_match_expected_list_refs(self):
        expected = {
            "name": "Hagezi Pro++",
            "action": "block",
            "enabled": True,
            "filters": ["dns"],
            "precedence": 10000,
            "traffic": "any(dns.domains[*] in $12345678-1234-1234-1234-123456789012)",
        }
        self.assertTrue(updater.policy_response_matches(expected, expected))
        wrong = dict(expected, enabled=False)
        self.assertFalse(updater.policy_response_matches(wrong, expected))

    def test_projected_list_count(self):
        self.assertEqual(updater.estimate_final_list_count(246, 3, 4), 247)

    def test_quota_defaults_to_current_usage(self):
        self.assertEqual(updater.resolve_gateway_list_limit(0, 246), 246)

    def test_explicit_verified_quota_may_allow_growth(self):
        self.assertEqual(updater.resolve_gateway_list_limit(300, 246), 300)

    def test_verified_297_list_minimum_allows_growth_from_247(self):
        self.assertEqual(updater.resolve_gateway_list_limit(297, 247), 297)

    def test_quota_below_current_usage_is_rejected(self):
        with self.assertRaises(ValueError):
            updater.resolve_gateway_list_limit(100, 246)

    def test_negative_quota_is_rejected(self):
        with self.assertRaises(ValueError):
            updater.resolve_gateway_list_limit(-1, 246)

    def test_other_policy_list_references_are_protected(self):
        list_id = "12345678-1234-1234-1234-123456789012"
        rules = [
            {"id": "managed-rule", "traffic": "any(dns.domains[*] in $" + list_id + ")"},
            {"id": "other-rule", "traffic": "any(dns.domains[*] in $" + list_id + ")"},
        ]
        self.assertEqual(updater.referenced_list_ids(rules, {"managed-rule"}), {list_id})


class PaginationTests(unittest.TestCase):
    @staticmethod
    def api_response(items, result_info=None):
        payload = {"success": True, "result": items}
        if result_info is not None:
            payload["result_info"] = result_info
        response = Mock()
        response.status_code = 200
        response.json.return_value = payload
        return response

    def test_stops_when_gateway_ignores_page_parameter(self):
        complete_collection = [{"id": f"list-{index}"} for index in range(3)]
        response = self.api_response(complete_collection)
        with patch.object(updater, "api_request", return_value=response) as request:
            result = updater.get_all_paginated("https://example.test/lists", per_page=2)

        self.assertEqual(result, complete_collection)
        self.assertEqual(request.call_count, 2)
        self.assertIn("page=2", request.call_args.args[1])

    def test_reads_real_pages_and_deduplicates_overlapping_items(self):
        first_page = self.api_response(
            [{"id": "one"}, {"id": "two"}],
            {"total_count": 3, "per_page": 2},
        )
        second_page = self.api_response(
            [{"id": "two"}, {"id": "three"}],
            {"total_count": 3, "per_page": 2},
        )
        with patch.object(
            updater, "api_request", side_effect=[first_page, second_page]
        ) as request:
            result = updater.get_all_paginated("https://example.test/lists", per_page=2)

        self.assertEqual([item["id"] for item in result], ["one", "two", "three"])
        self.assertEqual(request.call_count, 2)

    def test_repeated_page_with_incomplete_total_fails_closed(self):
        page = self.api_response(
            [{"id": "one"}, {"id": "two"}],
            {"total_count": 4, "per_page": 2},
        )
        with patch.object(updater, "api_request", return_value=page):
            with self.assertRaisesRegex(RuntimeError, "Repeated page"):
                updater.get_all_paginated("https://example.test/lists", per_page=2)

    def test_pagination_has_a_hard_page_limit(self):
        responses = [
            self.api_response([{"id": "one"}]),
            self.api_response([{"id": "two"}]),
        ]
        with patch.object(updater, "MAX_PAGINATION_PAGES", 2):
            with patch.object(updater, "api_request", side_effect=responses):
                with self.assertRaisesRegex(RuntimeError, "MAX_PAGINATION_PAGES=2"):
                    updater.get_all_paginated("https://example.test/lists", per_page=1)


if __name__ == "__main__":
    unittest.main()
