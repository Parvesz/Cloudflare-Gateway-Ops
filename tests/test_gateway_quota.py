import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import requests
from check_gateway_quota import (
    GatewayQuotaChecker,
    is_quota_rejection,
    main,
    managed_list_counts,
    validate_probe_count,
)


class QuotaClassificationTests(unittest.TestCase):
    def test_explicit_quota_message_is_classified(self):
        self.assertTrue(is_quota_rejection([
            {"code": 10000, "message": "Maximum number of Gateway lists reached."}
        ]))

    def test_generic_permission_error_is_not_quota(self):
        self.assertFalse(is_quota_rejection([
            {"code": 9109, "message": "Unauthorized to access this resource."}
        ]))

    def test_rate_limit_is_not_list_capacity(self):
        self.assertFalse(is_quota_rejection([
            {"code": 10000, "message": "Rate limit exceeded; retry later."}
        ]))

    def test_list_item_limit_is_not_list_count_limit(self):
        self.assertFalse(is_quota_rejection([
            {"code": 10000, "message": "Maximum number of list items reached."}
        ]))


class ManagedListInventoryTests(unittest.TestCase):
    def test_counts_only_project_owned_lists_by_tier(self):
        inventory = [
            {"name": "Hagezi_Pro++_List_1", "description": "Hagezi Pro++ Chunk 1/246"},
            {"name": "Hagezi_Pro++_List_2", "description": "Cloudflare-Gateway-Ops managed list"},
            {"name": "Hagezi_Pro++_List_3", "description": "Manually created list, not owned by this updater"},
            {"name": "Hagezi_Pro_List_1", "description": "Cloudflare-Gateway-Adblock-Updater"},
            {"name": "Hagezi_Normal_List_1", "description": "Hagezi Normal Chunk 1/80"},
        ]
        self.assertEqual(managed_list_counts(inventory), {"Pro++": 2, "Pro": 1, "Normal": 1, "Light": 0})

    def test_does_not_count_wrong_prefix_or_wrong_owner(self):
        inventory = [
            {"name": "Hagezi_Pro++_List_1", "description": "unrelated"},
            {"name": "Other_List_1", "description": "Hagezi Pro++ Chunk 1/4"},
        ]
        self.assertEqual(managed_list_counts(inventory), {"Pro++": 0, "Pro": 0, "Normal": 0, "Light": 0})


class QuotaProbeReconciliationTests(unittest.TestCase):
    def test_ambiguous_create_and_failed_reconciliation_are_reported(self):
        checker = GatewayQuotaChecker.__new__(GatewayQuotaChecker)
        with patch.object(
            checker, "create_probe_list", side_effect=requests.Timeout("ambiguous create")
        ) as create:
            with patch.object(
                checker, "get_all_lists", side_effect=RuntimeError("inventory unavailable")
            ):
                result = checker.probe([], 1)
        create.assert_called_once()
        self.assertFalse(result["cleanup_verified"])
        self.assertTrue(result["ambiguous_create"])
        self.assertEqual(len(result["unresolved_probe_names"]), 1)
        self.assertIsNone(result["remaining_probe_lists"][0]["id"])
        self.assertIn("inventory unavailable", result["final_inventory_error"])

    def test_main_writes_failure_report_when_initial_inventory_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            report_path = os.path.join(directory, "quota.json")
            with patch.dict(os.environ, {
                "CLOUDFLARE_ACCOUNT_ID": "test-account",
                "CLOUDFLARE_API_TOKEN": "test-token",
            }):
                with patch.object(sys, "argv", [
                    "check_gateway_quota.py", "--output", report_path
                ]):
                    with patch.object(
                        GatewayQuotaChecker, "get_all_lists",
                        side_effect=RuntimeError("read failed"),
                    ):
                        self.assertEqual(main(), 1)
            with open(report_path, encoding="utf-8") as report_file:
                report = json.load(report_file)
            self.assertEqual(report["status"], "failed")
            self.assertIn("read failed", report["error"])


class ProbeCountValidationTests(unittest.TestCase):
    def test_probe_count_of_50_is_allowed(self):
        validate_probe_count(50)

    def test_probe_count_of_101_is_allowed(self):
        validate_probe_count(101)

    def test_probe_count_above_101_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "between 0 and 101"):
            validate_probe_count(102)

    def test_read_only_probe_count_is_allowed(self):
        validate_probe_count(0)

    def test_negative_probe_count_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "between 0 and 101"):
            validate_probe_count(-1)


if __name__ == "__main__":
    unittest.main()
