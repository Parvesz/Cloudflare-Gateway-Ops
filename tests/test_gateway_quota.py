import unittest

from check_gateway_quota import is_quota_rejection, validate_probe_count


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


class ProbeCountValidationTests(unittest.TestCase):
    def test_probe_count_of_50_is_allowed(self):
        validate_probe_count(50)

    def test_probe_count_above_50_is_rejected(self):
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
