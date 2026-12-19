"""Check the Hindsight Cloud contract without sending data off the machine."""

import os
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from backend.memory import HindsightAdapter, LocalMemory, MemoryManager, MemoryRecord


def fixture_record():
    return MemoryRecord(
        id="mem-example", service="checkout", environment="demo", pattern="session-replay",
        incident_id="example", summary="Synthetic exercise completed.",
        lesson="Verify session invalidation separately from checkout recovery.",
        evidence=["IAM-104"], checks_performed=["Checked session state"],
        outcome="contained", created_at="2026-12-17T01:00:00Z",
        config_at_time="checkout-v41", known_good_config="checkout-v41",
    )


class HindsightContractTests(unittest.TestCase):
    def test_retain_and_recall_use_bank_routes_and_scoped_payloads(self):
        verified = fixture_record()
        save_response = Mock(status_code=200)
        save_response.json.return_value = {"success": True}
        recall_response = Mock(status_code=200)
        recall_response.json.return_value = {
            "results": [{"id": "fact-1", "document_id": "mem-example", "text": verified.lesson}],
        }
        with patch.dict(os.environ, {"HINDSIGHT_BANK_ID": "synthetic-bank"}):
            adapter = HindsightAdapter(api_key="test-only", base_url="https://example.invalid")
        with patch("backend.memory.requests.post", side_effect=[save_response, recall_response]) as post:
            self.assertTrue(adapter.save(verified))
            recalled = adapter.recall("checkout", "demo", "session-replay", 3)
        retain_call, recall_call = post.call_args_list
        endpoint = "https://example.invalid/v1/default/banks/synthetic-bank/memories"
        self.assertEqual(retain_call.args[0], endpoint)
        self.assertEqual(recall_call.args[0], endpoint + "/recall")
        entry = retain_call.kwargs["json"]["items"][0]
        self.assertEqual(entry["document_id"], "mem-example")
        self.assertIn("IAM-104", entry["content"])
        self.assertEqual(entry["tags"], recall_call.kwargs["json"]["tags"])
        self.assertEqual(recall_call.kwargs["json"]["tags_match"], "all_strict")
        self.assertFalse(retain_call.kwargs["allow_redirects"])
        self.assertEqual(recalled[0].lesson, verified.lesson)
        self.assertIn("mem-example", recalled[0].evidence)

    def test_cloud_failure_labels_a_matching_local_fallback(self):
        with TemporaryDirectory() as directory:
            manager = MemoryManager()
            manager.local = LocalMemory(Path(directory))
            manager.local.save(fixture_record())
            manager.hindsight = HindsightAdapter(api_key="test-only", base_url="https://example.invalid")
            with patch("backend.memory.requests.post", side_effect=requests.Timeout):
                backend, status, records, message = manager.recall("checkout", "demo", "session-replay")
            self.assertEqual((backend, status), ("local", "recalled"))
            self.assertEqual(records[0].id, "mem-example")
            self.assertIn("Hindsight unavailable", message)

    def test_empty_cloud_recall_is_not_mislabeled_local_memory(self):
        response = Mock(status_code=200)
        response.json.return_value = {"results": []}
        manager = MemoryManager()
        manager.hindsight = HindsightAdapter(api_key="test-only", base_url="https://example.invalid")
        with patch("backend.memory.requests.post", return_value=response):
            backend, status, records, _ = manager.recall("checkout", "demo", "session-replay")
        self.assertEqual((backend, status, records), ("hindsight", "empty", []))
