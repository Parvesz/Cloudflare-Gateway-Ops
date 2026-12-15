import unittest

from derive_gateway_capacity import derive_capacity


class GatewayCapacityDerivationTests(unittest.TestCase):
    def test_exact_standard_account_limits_are_saved(self):
        lists = {
            "gateway_lists_in_use": 23,
            "probe": {
                "outcome": "quota_boundary_observed",
                "inferred_account_limit": 100,
                "cleanup_verified": True,
            },
        }
        entries = {
            "status": "capacity_reached",
            "highest_confirmed_count": 1000,
            "capacity_reached": True,
            "cleanup": {"success": True},
        }
        result = derive_capacity(lists, entries)
        self.assertEqual(result["max_gateway_lists"], 100)
        self.assertTrue(result["gateway_list_limit_exact"])
        self.assertEqual(result["max_entries_per_gateway_list"], 1000)
        self.assertTrue(result["entry_limit_exact"])

    def test_verified_lower_bound_is_not_mislabelled_as_exact(self):
        lists = {
            "gateway_lists_in_use": 4,
            "probe": {
                "outcome": "at_least",
                "at_least_supported_list_count": 105,
                "cleanup_verified": True,
            },
        }
        entries = {
            "status": "target_verified",
            "highest_confirmed_count": 10000,
            "capacity_reached": False,
            "cleanup": {"success": True},
        }
        result = derive_capacity(lists, entries)
        self.assertEqual(result["max_gateway_lists"], 105)
        self.assertFalse(result["gateway_list_limit_exact"])
        self.assertEqual(result["max_entries_per_gateway_list"], 10000)
        self.assertFalse(result["entry_limit_exact"])

    def test_exact_account_limit_below_initial_default_is_preserved(self):
        lists = {
            "gateway_lists_in_use": 37,
            "probe": {
                "outcome": "quota_boundary_observed",
                "inferred_account_limit": 37,
                "cleanup_verified": True,
            },
        }
        entries = {
            "status": "capacity_reached",
            "highest_confirmed_count": 1000,
            "capacity_reached": True,
            "cleanup": {"success": True},
        }
        self.assertEqual(derive_capacity(lists, entries)["max_gateway_lists"], 37)

    def test_refuses_to_save_if_list_probe_cleanup_is_unverified(self):
        lists = {
            "gateway_lists_in_use": 10,
            "probe": {
                "outcome": "at_least",
                "at_least_supported_list_count": 20,
                "cleanup_verified": False,
            },
        }
        entries = {
            "status": "capacity_reached",
            "highest_confirmed_count": 1000,
            "capacity_reached": True,
            "cleanup": {"success": True},
        }
        with self.assertRaisesRegex(ValueError, "list capacity probe cleanup"):
            derive_capacity(lists, entries)

    def test_refuses_to_save_if_entry_probe_cleanup_is_unverified(self):
        lists = {
            "gateway_lists_in_use": 10,
            "probe": {
                "outcome": "at_least",
                "at_least_supported_list_count": 20,
                "cleanup_verified": True,
            },
        }
        entries = {
            "status": "capacity_reached",
            "highest_confirmed_count": 1000,
            "capacity_reached": True,
            "cleanup": {"success": False},
        }
        with self.assertRaisesRegex(ValueError, "entry-capacity probe cleanup"):
            derive_capacity(lists, entries)

    def test_refuses_inconclusive_list_quota_rejection(self):
        lists = {
            "gateway_lists_in_use": 10,
            "probe": {
                "outcome": "quota_boundary_observed",
                "inferred_account_limit": None,
                "cleanup_verified": True,
            },
        }
        entries = {
            "status": "capacity_reached",
            "highest_confirmed_count": 1000,
            "capacity_reached": True,
            "cleanup": {"success": True},
        }
        with self.assertRaisesRegex(ValueError, "exact account limit"):
            derive_capacity(lists, entries)


if __name__ == "__main__":
    unittest.main()
