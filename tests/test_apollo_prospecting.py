"""Unit tests for Apollo company enrichment routing."""

import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

CLIENT = (
    Path(__file__).resolve().parents[1]
    / "starters" / "apollo-prospecting" / "lib" / "apollo_client.py"
)


class ApolloEnrichmentTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("prospecting_apollo_client", CLIENT)
        self.client = importlib.util.module_from_spec(spec)
        self.http = Mock()
        with patch.dict(sys.modules, {"requests": self.http}):
            spec.loader.exec_module(self.client)

    def test_monid_key_alone_returns_apollo_output(self):
        domain = "例子.example"
        output = {"organization": {"id": "org-1", "name": "例子"}}
        self.http.post.return_value = Mock(status_code=200)
        self.http.post.return_value.json.return_value = {
            "status": "COMPLETED",
            "output": output,
        }

        with patch.dict(os.environ, {"MONID_API_KEY": "test-key"}, clear=True):
            with patch.object(self.client, "_key") as apollo_key:
                self.assertEqual(self.client.enrich_company(domain), output)
                apollo_key.assert_not_called()

        self.http.post.assert_called_once()
        args, kwargs = self.http.post.call_args
        self.assertEqual(args, ("https://api.monid.ai/v1/run",))
        self.assertEqual(kwargs["headers"], {
            "Authorization": "Bearer test-key",
            "Content-Type": "application/json; charset=utf-8",
        })
        self.assertIn(domain.encode("utf-8"), kwargs["data"])
        self.assertEqual(json.loads(kwargs["data"]), {
            "provider": "apollo",
            "endpoint": "/organizations/enrich",
            "input": {"queryParams": {"domain": domain}},
        })

    def test_provider_not_found_uses_apollo_error_handling(self):
        self.http.post.return_value = Mock(status_code=200)
        self.http.post.return_value.json.return_value = {
            "status": "COMPLETED",
            "providerResponse": {"httpStatus": 404, "error": "No match"},
        }

        with patch.dict(os.environ, {"MONID_API_KEY": "test-key"}, clear=True):
            with patch("builtins.print") as log:
                self.assertIsNone(self.client.enrich_company("example.com"))
                log.assert_called_once_with("  HTTP 404: No match")

    def test_async_run_polls_until_completed(self):
        output = {"organization": {"id": "org-1"}}
        self.http.post.return_value = Mock(status_code=202)
        self.http.post.return_value.json.return_value = {"runId": "run-1"}
        self.http.get.side_effect = [
            Mock(status_code=200, **{"json.return_value": {"status": "RUNNING"}}),
            Mock(status_code=200, **{"json.return_value": {
                "status": "COMPLETED",
                "output": output,
            }}),
        ]

        with patch.dict(os.environ, {"MONID_API_KEY": "test-key"}, clear=True):
            with patch.object(self.client.time, "sleep"):
                self.assertEqual(self.client.enrich_company("example.com"), output)

        self.http.post.assert_called_once()
        self.assertEqual(self.http.get.call_count, 2)
        for call in self.http.get.call_args_list:
            self.assertEqual(call.args, ("https://api.monid.ai/v1/runs/run-1",))
            self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer test-key"})

    def test_without_monid_key_uses_apollo(self):
        output = {"organization": {"id": "org-1"}}
        self.http.post.return_value = Mock(status_code=200)
        self.http.post.return_value.json.return_value = output

        with patch.dict(os.environ, {"APOLLO_API_KEY": "apollo-key"}, clear=True):
            self.assertEqual(self.client.enrich_company("example.com"), output)

        self.http.post.assert_called_once_with(
            "https://api.apollo.io/api/v1/organizations/enrich",
            headers={
                "accept": "application/json",
                "Content-Type": "application/json",
                "X-Api-Key": "apollo-key",
            },
            json={"domain": "example.com"},
            timeout=45,
        )
