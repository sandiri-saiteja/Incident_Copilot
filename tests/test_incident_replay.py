"""Verify the replay fixtures and a running local Incident Copilot instance."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


BASE_URL = os.environ.get("INCIDENT_TEST_URL", "").rstrip("/")
FIXTURE_PATH = Path(__file__).resolve().parents[1] / "scenarios.json"


class FixtureTests(unittest.TestCase):
    def test_cases_cover_containment_approval_and_manual_review(self):
        scenarios = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))["scenarios"]
        by_id = {scenario["id"]: scenario for scenario in scenarios}
        self.assertEqual(len(by_id), len(scenarios))
        self.assertEqual(
            set(by_id),
            {"checkout-confirmed", "checkout-repeat", "checkout-approved", "checkout-review"},
        )
        first = by_id["checkout-confirmed"]
        repeat = by_id["checkout-repeat"]
        self.assertEqual(first["pattern"], repeat["pattern"])
        self.assertNotEqual(first["active_config"], first["known_good_config"])
        self.assertTrue(first["signals"]["confirmed_compromise"])
        self.assertEqual(by_id["checkout-approved"]["signals"]["approval_status"], "valid")
        self.assertFalse(by_id["checkout-review"]["signals"]["confirmed_compromise"])
        self.assertEqual(by_id["checkout-review"]["signals"]["approval_status"], "expired")
        for case in scenarios:
            with self.subTest(case=case["id"]):
                self.assertTrue(case["events"])
                self.assertTrue(case["outcome"]["evidence"])
                self.assertEqual([item["time"] for item in case["events"]],
                                 sorted(item["time"] for item in case["events"]))


class PersistenceTests(unittest.TestCase):
    def test_confirmed_lesson_survives_a_new_application_process(self):
        with tempfile.TemporaryDirectory(prefix="incident-memory-test-") as directory:
            env = dict(os.environ, INCIDENT_DATA_DIR=directory)
            for variable in ("HINDSIGHT_API_KEY", "GROQ_API_KEY"):
                env[variable] = ""
            first_process = """
from app import app
client = app.test_client()
record = client.post('/api/run', json={
    'scenario_id': 'checkout-confirmed', 'use_memory': False,
})
assert record.status_code == 201
incident_id = record.get_json()['id']
assert client.post(f'/api/incidents/{incident_id}/restore', json={}).status_code == 200
confirmed = client.post(f'/api/incidents/{incident_id}/confirm', json={})
assert confirmed.status_code == 200 and confirmed.get_json()['state']['confirmed']
"""
            second_process = """
from app import app
client = app.test_client()
record = client.post('/api/run', json={
    'scenario_id': 'checkout-repeat', 'use_memory': True,
})
memory = record.get_json()['memory']
assert memory['status'] == 'recalled' and memory['backend'] == 'local'
assert 'Verify session invalidation independently' in memory['results'][0]['lesson']
"""
            for script in (first_process, second_process):
                completed = subprocess.run(
                    [sys.executable, "-B", "-c", script], env=env, cwd=FIXTURE_PATH.parent,
                    check=False, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr)


@unittest.skipUnless(BASE_URL, "Set INCIDENT_TEST_URL for a running local demo instance")
class IncidentHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if urlparse(BASE_URL).hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Run these acceptance tests against a local synthetic demo instance.")

    def request(self, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = Request(BASE_URL + path, data=data, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=10) as response:
            self.assertEqual(response.headers.get_content_type(), "application/json")
            return json.load(response)

    def replay(self, scenario, *, use_memory=False):
        return self.request("/api/run", {"scenario_id": scenario, "use_memory": use_memory})

    def test_browser_entry_and_scenario_catalogue(self):
        with urlopen(BASE_URL + "/", timeout=10) as response:
            self.assertEqual(response.headers.get_content_type(), "text/html")
            self.assertIn("Incident Copilot", response.read().decode("utf-8"))
        catalogue = self.request("/api/scenarios")
        self.assertEqual({item["id"] for item in catalogue["scenarios"]},
                         {"checkout-confirmed", "checkout-repeat", "checkout-approved", "checkout-review"})

    def test_containment_restore_and_repeated_restore(self):
        incident = self.replay("checkout-confirmed")
        self.assertEqual(incident["state"]["session"], "revoked")
        self.assertTrue(incident["state"]["can_restore"])
        self.assertNotEqual(incident["state"]["config"], incident["state"]["known_good_config"])
        path = f"/api/incidents/{incident['id']}"
        restored = self.request(path + "/restore", {})
        self.assertEqual(restored["state"]["config"], restored["state"]["known_good_config"])
        self.assertFalse(restored["state"]["can_restore"])
        recovery = [item for item in restored["timeline"] if item["kind"] == "recovery"]
        self.assertEqual(len(recovery), 1)
        self.assertIn(incident["state"]["config"], recovery[0]["detail"])
        self.assertIn(restored["state"]["config"], recovery[0]["detail"])
        times = [datetime.fromisoformat(item["time"].replace("Z", "+00:00"))
                 for item in restored["timeline"]]
        self.assertEqual(times, sorted(times))
        try:
            self.request(path + "/restore", {})
        except HTTPError as error:
            self.assertIn(error.code, {400, 409, 422})
        current = self.request(path)
        self.assertEqual(current["timeline"], restored["timeline"])
        self.assertEqual(current["state"]["session"], "revoked")

    def test_valid_and_expired_approvals_do_not_revoke_sessions(self):
        for scenario, risk in [("checkout-approved", "routine"), ("checkout-review", "review")]:
            with self.subTest(scenario=scenario):
                incident = self.replay(scenario)
                self.assertEqual(incident["risk"], risk)
                self.assertNotEqual(incident["state"]["session"], "revoked")
                self.assertFalse(incident["state"]["can_restore"])
                self.assertFalse(any(item["kind"] == "recovery" for item in incident["timeline"]))

    def test_confirmed_outcome_changes_fresh_brief_not_policy(self):
        first = self.replay("checkout-confirmed")
        first_path = f"/api/incidents/{first['id']}"
        self.request(first_path + "/restore", {})
        confirmed = self.request(first_path + "/confirm", {})
        self.assertTrue(confirmed["state"]["confirmed"])
        disabled = self.replay("checkout-repeat", use_memory=False)
        enabled = self.replay("checkout-repeat", use_memory=True)
        self.assertNotEqual(first["id"], enabled["id"])
        self.assertNotEqual(disabled["id"], enabled["id"])
        self.assertEqual(disabled["memory"]["status"], "disabled")
        self.assertEqual(enabled["memory"]["status"], "recalled")
        self.assertFalse(disabled["memory"]["results"])
        self.assertTrue(enabled["memory"]["results"])
        self.assertEqual(disabled["state"]["session"], enabled["state"]["session"])
        disabled_brief = self.request(f"/api/incidents/{disabled['id']}/brief", {"kind": "next_check"})
        enabled_brief = self.request(f"/api/incidents/{enabled['id']}/brief", {"kind": "next_check"})
        self.assertNotEqual(disabled_brief["text"], enabled_brief["text"])
        for kind in ("challenge", "handoff"):
            response = self.request(f"/api/incidents/{enabled['id']}/brief", {"kind": kind})
            self.assertTrue(response["text"].strip())


if __name__ == "__main__":
    unittest.main()
