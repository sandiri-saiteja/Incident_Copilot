"""Verify rate-limited blocked-request alerts, zero leakage, and sanitized shield memory."""

import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from app import app
from backend.guardian_drill import FAILED, RECOVERED, GuardianDrill
from backend.live import AlertFeed
from backend.memory import MemoryManager
from backend.shield import RequestShield, SHIELD_MEMORY_SCOPE


class ShieldWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.directory = self.enterContext(TemporaryDirectory())
        self.now = 100.0
        self.shield = RequestShield(
            alert_window_seconds=10.0,
            memory_cooldown_seconds=60.0,
            clock=lambda: self.now,
        )
        self.alerts = AlertFeed()
        self.drill = GuardianDrill()
        self.enterContext(patch.dict("os.environ", {
            "INCIDENT_DATA_DIR": self.directory,
            "ULTRON_INGEST_TOKEN": "valid-intake-token-123",
        }))
        self.memory = MemoryManager()
        self.enterContext(patch("backend.live.shield", self.shield))
        self.enterContext(patch("backend.live.alerts", self.alerts))
        self.enterContext(patch("backend.live.guardian_drill", self.drill))
        self.enterContext(patch.dict(app.extensions, nms_memory=self.memory))
        self.addCleanup(self.wait_for_workers)
        self.headers = {"Authorization": "Bearer valid-intake-token-123"}

    def wait_for_workers(self):
        for worker in (self.shield.memory_worker, self.drill.memory_worker):
            if worker:
                worker.join(5)
                self.assertFalse(worker.is_alive())

    def status(self):
        response = self.client.get("/api/live/shield")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return response.get_json()

    def wait_for_memory(self, reason, state):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            entry = self.status()["by_reason"][reason]
            if entry["memory"] == state:
                return entry
            sleep(0.01)
        self.fail(f"Expected shield memory state {state!r} for {reason!r}.")

    def test_rejections_track_allowlisted_categories_without_leaking_secrets(self):
        secret_token = "attacker-forged-token-zzz999"
        secret_body = "super-secret-password-888"

        # Disabled intake (404) must not be counted as an attack.
        with patch.dict("os.environ", {"ULTRON_INGEST_TOKEN": ""}):
            res = self.client.post("/api/live/guardian", json={"event": FAILED})
            self.assertEqual(res.status_code, 404)
        self.assertEqual(self.status()["total_blocked"], 0)

        # 401 unauthorized with forged token + raw body
        res = self.client.post(
            "/api/live/guardian",
            headers={"Authorization": f"Bearer {secret_token}"},
            json={"password": secret_body},
        )
        self.assertEqual(res.status_code, 401)

        # 415 non-JSON
        res = self.client.post("/api/live/report", headers=self.headers, data=secret_body)
        self.assertEqual(res.status_code, 415)

        # 400 broken JSON syntax
        res = self.client.post(
            "/api/live/report",
            headers={**self.headers, "Content-Type": "application/json"},
            data=f"{{bad:{secret_body}",
        )
        self.assertEqual(res.status_code, 400)

        # 422 schema violation with extra field
        res = self.client.post(
            "/api/live/report",
            headers=self.headers,
            json={"title": "x", "service": "s", "location": "l", "secret": secret_body},
        )
        self.assertEqual(res.status_code, 422)

        # 409 recovery before failure
        res = self.client.post(
            "/api/live/guardian",
            headers=self.headers,
            json={
                "event": RECOVERED,
                "report_id": "1797649400000099",
                "occurred_at": "2026-12-19T03:15:01Z",
            },
        )
        self.assertEqual(res.status_code, 409)

        # Feed remains clean (no alert pollution from rejected requests).
        self.assertIsNone(self.alerts.latest())

        self.wait_for_memory("unauthorized", "local")
        self.wait_for_memory("malformed_payload", "local")
        self.wait_for_memory("out_of_order_recovery", "local")

        state = self.status()
        self.assertEqual(state["total_blocked"], 5)
        self.assertTrue(state["active_alert"])
        self.assertEqual(state["by_reason"]["unauthorized"]["count"], 1)
        self.assertEqual(state["by_reason"]["malformed_payload"]["count"], 3)
        self.assertEqual(state["by_reason"]["out_of_order_recovery"]["count"], 1)

        serialized = json.dumps(state)
        self.assertNotIn(secret_token, serialized)
        self.assertNotIn(secret_body, serialized)
        self.assertNotIn("valid-intake-token-123", serialized)

        # Verify persisted local memory records contain zero raw secrets.
        memory_dir = Path(self.directory) / "memory"
        files = list(memory_dir.glob("shield-*.json"))
        self.assertEqual(len(files), 3)
        for path in files:
            content = path.read_text(encoding="utf-8")
            self.assertNotIn(secret_token, content)
            self.assertNotIn(secret_body, content)
            self.assertNotIn("valid-intake-token-123", content)

        # Fresh instance reads persisted SQLite counters and memory states.
        fresh_state = RequestShield(clock=lambda: self.now + 999).status()
        self.assertEqual(fresh_state["total_blocked"], 5)
        self.assertFalse(fresh_state["active_alert"])
        self.assertEqual(fresh_state["by_reason"]["unauthorized"]["memory"], "local")

    def test_rate_limits_alerts_and_hindsight_memory_retention(self):
        with patch.dict("os.environ", HINDSIGHT_API_KEY="isolated-shield-test"):
            memory = MemoryManager(use_hindsight=True)
        self.enterContext(patch.dict(app.extensions, nms_memory=memory))
        saving = Event()
        release = Event()

        def fake_post(url, payload):
            saving.set()
            self.assertTrue(release.wait(5))
            return type("Response", (), {"json": lambda self: {"success": True}})()

        with patch.object(memory.hindsight, "post", side_effect=fake_post) as post:
            for _ in range(5):
                res = self.client.post("/api/live/guardian", json={"event": FAILED})
                self.assertEqual(res.status_code, 401)
            try:
                self.assertTrue(saving.wait(5))
                mid = self.status()
                self.assertEqual(mid["total_blocked"], 5)
                self.assertEqual(len(mid["recent_events"]), 1)
                self.assertEqual(mid["recent_events"][0]["suppressed_count"], 4)
                self.assertEqual(mid["by_reason"]["unauthorized"]["memory"], "pending")
            finally:
                release.set()

            self.wait_for_memory("unauthorized", "hindsight")
            self.assertEqual(post.call_count, 1)
            item = post.call_args.args[1]["items"][0]
            service, environment, pattern = SHIELD_MEMORY_SCOPE
            self.assertIn(f"service:{service}", item["tags"])
            self.assertIn(f"environment:{environment}", item["tags"])
            self.assertIn(f"pattern:{pattern}", item["tags"])
            self.assertIn("unauthorized intake request", item["content"])
            self.assertIn("Observed NMS intake rejection", item["content"])
            self.assertEqual(item["context"], "Aggregated NMS Shield alert")

            # After alert window (10s) but inside memory cooldown (60s): new event row, no new Hindsight write.
            self.now += 15.0
            self.assertEqual(self.client.post("/api/live/guardian", json={"event": FAILED}).status_code, 401)
            after_window = self.status()
            self.assertEqual(after_window["total_blocked"], 6)
            self.assertEqual(len(after_window["recent_events"]), 2)
            self.assertEqual(after_window["recent_events"][0]["suppressed_count"], 0)
            self.assertEqual(post.call_count, 1)

            # After memory cooldown (60s): queues a fresh Hindsight retention job.
            self.now += 50.0
            self.assertEqual(self.client.post("/api/live/guardian", json={"event": FAILED}).status_code, 401)
            deadline = monotonic() + 5
            while monotonic() < deadline and post.call_count < 2:
                sleep(0.01)
            self.assertEqual(post.call_count, 2)
            self.wait_for_workers()
            self.assertEqual(self.status()["total_blocked"], 7)

    def test_memory_failure_marks_unavailable(self):
        class FailingMemory:
            def save(self, record):
                return {"local": False, "hindsight": False}

        self.enterContext(patch.dict(app.extensions, nms_memory=FailingMemory()))
        self.assertEqual(self.client.post("/api/live/report", json={}).status_code, 401)
        self.wait_for_memory("unauthorized", "unavailable")

    def test_intake_still_denies_when_shield_metrics_storage_fails(self):
        with patch.object(self.shield, "record", side_effect=sqlite3.OperationalError):
            with self.assertLogs(app.logger, level="WARNING"):
                response = self.client.post("/api/live/report", json={})
        self.assertEqual(response.status_code, 401)
        self.assertIsNone(self.alerts.latest())

    def test_ultron_recalls_shield_lessons_in_their_own_scope(self):
        self.assertEqual(self.client.post("/api/live/report", json={}).status_code, 401)
        self.wait_for_memory("unauthorized", "local")
        with patch.object(self.memory, "recall", wraps=self.memory.recall) as recall:
            response = self.client.post("/api/assistant/chat", json={
                "message": "What do you remember about blocked requests?"
            })
        self.assertEqual(response.status_code, 200)
        self.assertIn("Keep Bearer token verification enforced", response.get_json()["reply"])
        recall.assert_called_once_with(*SHIELD_MEMORY_SCOPE, limit=1)


if __name__ == "__main__":
    unittest.main()
