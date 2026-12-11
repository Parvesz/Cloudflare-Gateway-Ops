import unittest

from probe_gateway_list_entries import GatewayAPI, ProbeError, is_capacity_rejection


class EntryCapacityApiOperationTests(unittest.TestCase):
    def setUp(self):
        self.api = GatewayAPI("account-id", "token")

    def test_create_list_uses_gateway_domain_list_endpoint(self):
        calls = []
        self.api.request = lambda method, url, payload=None, params=None: (
            calls.append((method, url, payload))
            or {"status": 200, "body": {"success": True, "result": {"id": "list-id"}}}
        )
        self.assertEqual(self.api.create_list("probe", "temporary"), "list-id")
        self.assertEqual(calls[0][0:2], ("POST", self.api.base))
        self.assertEqual(calls[0][2], {
            "name": "probe", "type": "DOMAIN", "description": "temporary"
        })

    def test_append_uses_patch_and_value_objects(self):
        calls = []
        self.api.request = lambda method, url, payload=None, params=None: (
            calls.append((method, url, payload))
            or {"status": 200, "body": {"success": True, "result": {}}}
        )
        accepted, _ = self.api.append("list-id", ["a.invalid", "b.invalid"])
        self.assertTrue(accepted)
        self.assertEqual(calls[0][0:2], ("PATCH", f"{self.api.base}/list-id"))
        self.assertEqual(calls[0][2], {
            "append": [{"value": "a.invalid"}, {"value": "b.invalid"}]
        })

    def test_append_returns_false_only_for_explicit_capacity_rejection(self):
        self.api.request = lambda *args, **kwargs: {
            "status": 400,
            "body": {"success": False, "errors": [
                {"message": "Maximum number of list items reached."}
            ]},
        }
        accepted, _ = self.api.append("list-id", ["a.invalid"])
        self.assertFalse(accepted)

    def test_append_raises_for_permission_error(self):
        self.api.request = lambda *args, **kwargs: {
            "status": 403,
            "body": {"success": False, "errors": [
                {"message": "Unauthorized to access this resource."}
            ]},
        }
        with self.assertRaisesRegex(ProbeError, "other than a confirmed"):
            self.api.append("list-id", ["a.invalid"])

    def test_delete_requires_cloudflare_success(self):
        calls = []
        self.api.request = lambda method, url, payload=None, params=None: (
            calls.append((method, url))
            or {"status": 200, "body": {"success": True}}
        )
        self.assertTrue(self.api.delete_list("list-id"))
        self.assertEqual(calls, [("DELETE", f"{self.api.base}/list-id")])


class EntryCapacityVerificationTests(unittest.TestCase):
    def setUp(self):
        self.api = GatewayAPI("account-id", "token")

    def test_reads_total_count_from_paginated_items_endpoint(self):
        calls = []
        self.api.request = lambda method, url, payload=None, params=None: (
            calls.append((method, url, params))
            or {
                "status": 200,
                "body": {
                    "success": True,
                    "result_info": {"count": 1, "per_page": 1, "total_count": 1234},
                    "result": [{"value": "example.invalid"}],
                },
            }
        )
        self.assertEqual(self.api.get_count("list-id"), 1234)
        self.assertEqual(calls, [
            ("GET", f"{self.api.base}/list-id/items", {"per_page": "1"})
        ])

    def test_does_not_guess_total_from_paginated_items(self):
        self.api.request = lambda *args, **kwargs: {
            "status": 200,
            "body": {
                "success": True,
                "result_info": {"count": 1, "per_page": 1},
                "result": [{"value": "example.invalid"}],
            },
        }
        with self.assertRaises(ProbeError):
            self.api.get_count("list-id")


class EntryCapacityClassificationTests(unittest.TestCase):
    def test_explicit_maximum_items_message(self):
        self.assertTrue(is_capacity_rejection([
            {"code": 10000, "message": "Maximum number of list items reached."}
        ]))

    def test_explicit_items_limit_message(self):
        self.assertTrue(is_capacity_rejection([
            {"code": 10000, "message": "List item limit exceeded."}
        ]))

    def test_permission_error_is_not_capacity(self):
        self.assertFalse(is_capacity_rejection([
            {"code": 9109, "message": "Unauthorized to access this resource."}
        ]))

    def test_rate_limit_is_not_capacity(self):
        self.assertFalse(is_capacity_rejection([
            {"code": 10000, "message": "Rate limit exceeded; retry later."}
        ]))

    def test_generic_validation_error_is_not_capacity(self):
        self.assertFalse(is_capacity_rejection([
            {"code": 10000, "message": "Invalid domain value."}
        ]))

    def test_non_list_error_payload_is_not_capacity(self):
        self.assertFalse(is_capacity_rejection({"message": "Maximum list items reached"}))


if __name__ == "__main__":
    unittest.main()
