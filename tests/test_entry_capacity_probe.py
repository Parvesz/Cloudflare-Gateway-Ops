import argparse
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from probe_gateway_list_entries import (
    GatewayAPI,
    ProbeError,
    is_capacity_rejection,
    run_probe,
)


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


    def test_find_list_id_by_exact_name(self):
        self.api.client.get_all = lambda *args, **kwargs: [
            {"id": "other-id", "name": "other"},
            {"id": "probe-id", "name": "unique-probe"},
        ]
        self.assertEqual(self.api.find_list_id_by_name("unique-probe"), "probe-id")

    def test_find_list_id_refuses_duplicate_names(self):
        self.api.client.get_all = lambda *args, **kwargs: [
            {"id": "one", "name": "duplicate"},
            {"id": "two", "name": "duplicate"},
        ]
        with self.assertRaisesRegex(ProbeError, "multiple Gateway lists"):
            self.api.find_list_id_by_name("duplicate")

    def test_find_list_id_returns_none_when_absent(self):
        self.api.client.get_all = lambda *args, **kwargs: []
        self.assertIsNone(self.api.find_list_id_by_name("not-created"))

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



class EntryCapacityAmbiguousCreateCleanupTests(unittest.TestCase):
    class FakeApi:
        def __init__(self, recovered_id):
            self.recovered_id = recovered_id
            self.deleted = []

        def create_list(self, name, description):
            raise ProbeError("create response lost after submission")

        def find_list_id_by_name(self, name):
            return self.recovered_id

        def delete_list(self, list_id):
            self.deleted.append(list_id)
            return True

    def _run(self, fake_api):
        with tempfile.TemporaryDirectory() as directory:
            report_path = Path(directory) / "report.json"
            args = argparse.Namespace(
                max_entries=100,
                batch_size=100,
                report=report_path,
            )
            env = {
                "CLOUDFLARE_API_TOKEN": "test-token",
                "CLOUDFLARE_ACCOUNT_ID": "0" * 32,
                "GITHUB_RUN_ID": "test-run",
            }
            with patch.dict(os.environ, env):
                with patch("probe_gateway_list_entries.GatewayAPI", return_value=fake_api):
                    exit_code = run_probe(args)
            return exit_code, json.loads(report_path.read_text(encoding="utf-8"))

    def test_recovers_and_deletes_list_after_ambiguous_create(self):
        api = self.FakeApi("recovered-list-id")
        exit_code, report = self._run(api)
        self.assertEqual(exit_code, 1)
        self.assertEqual(api.deleted, ["recovered-list-id"])
        self.assertTrue(report["cleanup"]["reconciliation_attempted"])
        self.assertTrue(report["cleanup"]["recovered_after_ambiguous_create"])
        self.assertTrue(report["cleanup"]["success"])
        self.assertEqual(report["list_id"], "recovered-list-id")

    def test_verifies_absence_when_ambiguous_create_did_not_commit(self):
        api = self.FakeApi(None)
        exit_code, report = self._run(api)
        self.assertEqual(exit_code, 1)
        self.assertEqual(api.deleted, [])
        self.assertTrue(report["cleanup"]["verified_absent"])
        self.assertTrue(report["cleanup"]["success"])


if __name__ == "__main__":
    unittest.main()
