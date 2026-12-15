import unittest

from check_gateway_quota import is_quota_rejection, managed_list_counts, validate_probe_count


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
