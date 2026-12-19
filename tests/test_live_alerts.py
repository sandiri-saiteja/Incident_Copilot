"""Check that the checkout failure produces an accurate live alert."""

from datetime import datetime
import json
import os
import unittest
from unittest.mock import patch

from app import app, memory_manager
from backend.live import AlertFeed


def frame(raw):
    lines = raw.decode("utf-8").splitlines() if isinstance(raw, bytes) else raw.splitlines()
    fields = dict(line.split(": ", 1) for line in lines if ": " in line)
    if "data" in fields:
        fields["data"] = json.loads(fields["data"])
    return fields


class LiveAlertTests(unittest.TestCase):
    def test_initial_history_is_bounded_and_followed_by_live_events(self):
        feed = AlertFeed()
        for number in range(51):
            feed.publish({"title": f"Alert {number}"})

        with patch("backend.live.alerts", feed):
            with app.test_client().get("/api/live/events?history=1", buffered=False) as response:
                events = iter(response.response)
                self.assertIn(b"connected", next(events))
                feed.publish({"title": "New live event"})
                history = frame(next(events))
                self.assertEqual(history["event"], "history")
                self.assertEqual(len(history["data"]), 50)
                self.assertEqual(history["data"][0]["title"], "Alert 1")
                self.assertEqual(history["data"][-1]["title"], "Alert 50")
                live = frame(next(events))
                self.assertEqual(live["event"], "fault")
                self.assertEqual(live["data"]["title"], "New live event")
                self.assertGreater(int(live["id"]), int(history["id"]))

    def test_history_replaces_a_reconnect_gap(self):
        feed = AlertFeed()
        stream = feed.events(None, include_history=True)
        next(stream)
        first = frame(next(stream))
        self.assertEqual(first["data"], [])
        stream.close()

        for number in range(51):
            feed.publish({"title": f"Alert {number}"})
        resumed = feed.events(int(first["id"]), include_history=True)
        try:
            next(resumed)
            history = frame(next(resumed))
            self.assertEqual(history["event"], "history")
            self.assertEqual(history["data"][0]["title"], "Alert 1")
        finally:
            resumed.close()

    def test_connected_app_security_event_reaches_monitor(self):
        client = app.test_client()
        with patch("backend.live.alerts", AlertFeed()), patch.dict(os.environ, {"JARVIS_INGEST_TOKEN": "test-token"}):
            with client.get("/api/live/events", buffered=False) as stream:
                events = iter(stream.response)
                next(events)
                result = client.post("/api/live/report", headers={"Authorization": "Bearer test-token"}, json={
                    "kind": "security",
                    "title": "Protected test screen denied access",
                    "service": "Flutter test build",
                    "location": "Protected screen",
                    "cause": "The test account lacks permission.",
                    "occurred_at": "2026-12-18T12:00:00+05:30",
                })
                self.assertEqual(result.status_code, 202)
                alert = frame(next(events))["data"]
                self.assertEqual(alert["kind"], "security")
                self.assertEqual(alert["origin"], "connected-app")
                self.assertEqual(alert["service"], "Flutter test build")
                self.assertEqual(alert["occurred_at"], "2026-12-18T06:30:00+00:00")
                self.assertNotIn("code", alert)

    def test_connected_app_rejects_untrusted_or_invalid_reports(self):
        from tempfile import TemporaryDirectory
        from backend.shield import RequestShield

        client = app.test_client()
        feed = AlertFeed()
        shield_store = RequestShield()
        path = "/api/live/report"
        payload = {"title": "Request failed", "service": "Test app", "location": "Test screen"}
        headers = {"Authorization": "Bearer test-token"}
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"INCIDENT_DATA_DIR": directory}), \
                patch("backend.live.alerts", feed), patch("backend.live.shield", shield_store), \
                patch.dict(app.extensions, nms_memory=None):
            with patch.dict(os.environ, {"JARVIS_INGEST_TOKEN": ""}):
                self.assertEqual(client.post(path, json=payload, headers=headers).status_code, 404)
            with patch.dict(os.environ, {"JARVIS_INGEST_TOKEN": "test-token"}):
                self.assertEqual(client.post(path, json=payload).status_code, 401)
                self.assertEqual(client.post(path, json=payload, headers={"Authorization": "Bearer other"}).status_code, 401)
                self.assertEqual(client.post(path, data="plain", headers=headers).status_code, 415)
                self.assertEqual(client.post(path, json={**payload, "occurred_at": "2026-12-18"}, headers=headers).status_code, 422)
                self.assertEqual(client.post(path, json={**payload, "raw_log": "unexpected"}, headers=headers).status_code, 422)
                self.assertIsNone(feed.latest())
                self.assertEqual(shield_store.status()["total_blocked"], 5)

    def test_failed_checkout_pushes_time_source_cause_and_status(self):
        client = app.test_client()
        with patch("backend.live.alerts", AlertFeed()):
            stream = client.get("/api/live/events", buffered=False)
            try:
                events = iter(stream.response)
                self.assertEqual(stream.mimetype, "text/event-stream")
                self.assertIn(b"connected", next(events))
                self.assertEqual(client.get("/missing-page").status_code, 404)
                self.assertEqual(client.post("/api/demo/checkout").status_code, 415)
                self.assertEqual(client.post("/api/demo/checkout", json={}).status_code, 503)
                event = frame(next(events))
                self.assertEqual(event["event"], "fault")
                alert = event["data"]
                self.assertEqual(alert["code"], 503)
                self.assertEqual(alert["location"], "POST /api/demo/checkout")
                self.assertEqual(alert["service"], "Checkout simulator")
                self.assertIn("payment dependency", alert["cause"])
                self.assertTrue(datetime.fromisoformat(alert["occurred_at"]).tzinfo)
            finally:
                stream.close()

    def test_explicit_server_error_reports_unknown_cause(self):
        client = app.test_client()
        with patch("backend.live.alerts", AlertFeed()):
            stream = client.get("/api/live/events", buffered=False)
            try:
                events = iter(stream.response)
                next(events)
                result = client.post("/api/run", json={
                    "scenario_id": "checkout-confirmed", "use_memory": False,
                })
                path = f"/api/incidents/{result.get_json()['id']}"
                self.assertEqual(client.post(path + "/restore", json={}).status_code, 200)
                with patch.object(memory_manager, "save", return_value={"local": False, "hindsight": False}):
                    self.assertEqual(client.post(path + "/confirm", json={}).status_code, 503)
                alert = frame(next(events))["data"]
                self.assertEqual(alert["service"], "Incident Copilot")
                self.assertEqual(alert["location"], "POST /api/incidents/<incident_id>/confirm")
                self.assertIn("Cause unknown", alert["cause"])
            finally:
                stream.close()

    def test_reconnect_delivers_unseen_events(self):
        feed = AlertFeed()
        first = feed.events(None)
        next(first)
        feed.publish({"title": "First event"})
        received = frame(next(first))
        first.close()
        feed.publish({"title": "While disconnected"})

        resumed = feed.events(int(received["id"]), include_history=True)
        try:
            next(resumed)
            alert = frame(next(resumed))
            self.assertGreater(int(alert["id"]), int(received["id"]))
            self.assertEqual(alert["data"]["title"], "While disconnected")
        finally:
            resumed.close()
