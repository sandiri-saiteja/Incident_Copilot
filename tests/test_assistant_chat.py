"""Regression checks for live and replay conversations in the main-page assistant."""

import unittest

from app import app


class AssistantChatTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def ask(self, message, *, incident_id=None, topic=None):
        response = self.client.post("/api/assistant/chat", json={
            "message": message, "incident_id": incident_id, "topic": topic,
        })
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_live_question_and_followup_use_observed_evidence(self):
        self.assertEqual(self.client.post("/api/demo/checkout", json={}).status_code, 503)
        source = self.ask("Where did it happen?")
        self.assertIn("/api/demo/checkout", source["reply"])
        cause = self.ask("Why?", topic=source["topic"])
        self.assertIn("payment dependency", cause["reply"].lower())

    def test_replay_time_and_timeline_questions_leave_incident_state_alone(self):
        start = self.client.post("/api/run", json={
            "scenario_id": "checkout-confirmed", "use_memory": False,
        })
        self.assertEqual(start.status_code, 201)
        incident = start.get_json()
        first_time = incident["timeline"][0]["time"]
        timing = self.ask("When did it start?", incident_id=incident["id"])
        self.assertIn(first_time[:10], timing["reply"])
        timeline = self.ask("Show the timeline", incident_id=incident["id"])
        self.assertIn(incident["timeline"][-1]["title"], timeline["reply"])
        cause = self.ask("Why did it happen?", incident_id=incident["id"])
        self.assertRegex(cause["reply"].lower(), r"unconfirmed|not confirmed|under investigation|not established|not verified")
        now = self.client.get(f"/api/incidents/{incident['id']}").get_json()
        self.assertEqual(now["state"], incident["state"])

    def test_blank_message_is_a_json_error(self):
        response = self.client.post("/api/assistant/chat", json={"message": "   "})
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.get_json())
