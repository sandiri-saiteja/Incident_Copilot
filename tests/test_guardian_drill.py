"""The Guardian drill retains only the controlled failure and verified retry."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from app import app
from backend.guardian_drill import FAILED, HEARTBEAT, RECOVERED, GuardianDrill
from backend.live import AlertFeed
from backend.memory import MemoryManager
from guardian_bridge import PREFIX, guardian_signal


class GuardianDrillTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        directory = self.enterContext(TemporaryDirectory())
        self.store = GuardianDrill()
        self.alerts = AlertFeed()
        self.enterContext(patch.dict("os.environ", {
            "INCIDENT_DATA_DIR": directory, "JARVIS_INGEST_TOKEN": "guardian-drill-test",
        }))
        self.enterContext(patch("backend.live.guardian_drill", self.store))
        self.enterContext(patch("backend.live.alerts", self.alerts))
        self.enterContext(patch("backend.live._record_block"))
        self.memory = MemoryManager()
        self.enterContext(patch.dict(app.extensions, nms_memory=self.memory))
        self.addCleanup(self.wait_for_memory_worker)
        self.path = Path(directory) / "guardian-drill.sqlite3"
        self.report = {
            "event": FAILED,
            "report_id": "1797649400000000",
            "occurred_at": "2026-12-19T03:15:00Z",
        }

    def send(self, body, *, authorized=True):
        headers = {"Authorization": "Bearer guardian-drill-test"} if authorized else {}
        return self.client.post("/api/live/guardian", json=body, headers=headers)

    def status(self):
        response = self.client.get("/api/live/guardian")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return response.get_json()

    def wait_for_memory_worker(self):
        worker = self.store.memory_worker
        if worker:
            worker.join(5)
            self.assertFalse(worker.is_alive())

    def wait_for_memory(self, state):
        deadline = monotonic() + 5
        while monotonic() < deadline:
            report = self.status()["latest_report"]
            if report and report["memory"] == state:
                return report
            sleep(.01)
        self.fail(f"Expected Guardian drill memory state {state}.")

    def test_heartbeat_is_authentic_and_does_not_create_alerts_or_records(self):
        self.assertFalse(self.status()["online"])
        heartbeat = {"event": HEARTBEAT, "occurred_at": self.report["occurred_at"]}
        self.assertEqual(self.send(heartbeat, authorized=False).status_code, 401)
        with patch("backend.guardian_drill.monotonic", return_value=20):
            self.assertEqual(self.send(heartbeat).status_code, 202)
            self.assertTrue(self.status()["online"])
        with patch("backend.guardian_drill.monotonic", return_value=25):
            self.assertFalse(self.status()["online"])
        self.assertEqual(self.status()["last_seen"], "2026-12-19T03:15:00+00:00")
        self.assertIsNone(self.alerts.latest())
        self.assertFalse(self.path.exists())

    def test_retry_requires_failure_and_persists_reason_and_fix(self):
        recovered = {**self.report, "event": RECOVERED, "occurred_at": "2026-12-19T03:15:01Z"}
        self.assertEqual(self.send(recovered).status_code, 409)
        with patch.object(self.alerts, "publish", wraps=self.alerts.publish) as publish:
            self.assertEqual(self.send(self.report).status_code, 202)
            self.assertEqual(self.status()["latest_report"]["status"], "failed")
            self.assertIsNone(self.status()["latest_report"]["fix"])
            self.assertEqual(self.send(self.report).status_code, 202)
            self.assertEqual(self.send(recovered).status_code, 202)
            self.assertEqual(self.send(recovered).status_code, 202)
            self.assertEqual(publish.call_count, 2)
        self.assertEqual(self.alerts.latest()["kind"], "recovery")
        self.wait_for_memory("local")
        fresh_process_state = GuardianDrill().status()
        latest = fresh_process_state["latest_report"]
        self.assertEqual(latest["status"], "recovered")
        self.assertIn("failed the first sample", latest["reason"])
        self.assertIn("read the saved value back", latest["fix"])
        self.assertFalse(fresh_process_state["online"])

    def test_verified_recovery_queues_a_sanitized_hindsight_lesson(self):
        with patch.dict("os.environ", HINDSIGHT_API_KEY="isolated-drill-test"):
            memory = MemoryManager(use_hindsight=True)
        self.enterContext(patch.dict(app.extensions, nms_memory=memory))
        recovering = Event()
        finish = Event()

        def store_to_hindsight(url, payload):
            recovering.set()
            self.assertTrue(finish.wait(5))
            return type("Response", (), {"json": lambda self: {"success": True}})()

        with patch.object(memory.hindsight, "post", side_effect=store_to_hindsight) as post:
            self.assertEqual(self.send(self.report, authorized=False).status_code, 401)
            self.assertEqual(self.send(self.report).status_code, 202)
            self.assertIsNone(self.status()["latest_report"]["memory"])
            post.assert_not_called()
            recovered = {**self.report, "event": RECOVERED, "occurred_at": "2026-12-19T03:15:01Z"}
            self.assertEqual(self.send(recovered).status_code, 202)
            try:
                self.assertTrue(recovering.wait(5))
                self.assertEqual(self.status()["latest_report"]["memory"], "pending")
                self.assertEqual(self.send(recovered).status_code, 202)
                self.assertEqual(self.send({"event": HEARTBEAT, "occurred_at": recovered["occurred_at"]}).status_code, 202)
                self.assertTrue(self.status()["online"])
            finally:
                finish.set()
            self.wait_for_memory("hindsight")
            post.assert_called_once()
            item = post.call_args.args[1]["items"][0]
            self.assertIn("Verified synthetic Guardian recovery drill", item["content"])
            self.assertEqual(item["context"], "Verified Guardian recovery drill outcome")
            self.assertIn("read the saved value back", item["content"])
            self.assertIn("pattern:controlled-sync-recovery", item["tags"])

    def test_jarvis_recalls_the_guardian_lesson_from_agent_memory(self):
        self.assertEqual(self.send(self.report).status_code, 202)
        recovered = {**self.report, "event": RECOVERED, "occurred_at": "2026-12-19T03:15:01Z"}
        self.assertEqual(self.send(recovered).status_code, 202)
        self.wait_for_memory("local")
        reply = self.client.post("/api/assistant/chat", json={"message": "What do you remember about Guardian?"})
        self.assertEqual(reply.status_code, 200)
        text = reply.get_json()["reply"]
        self.assertIn("local demo store", text)
        self.assertIn("read the saved value back", text)

        with patch("backend.assistant.get_latest_alert", return_value={"origin": "guardian-drill"}), \
                patch.object(self.memory, "recall", wraps=self.memory.recall) as recall:
            checkout = self.client.post(
                "/api/assistant/chat", json={"message": "What do you remember about checkout?"}
            )
            self.assertEqual(checkout.status_code, 200)
            self.assertNotIn("read the saved value back", checkout.get_json()["reply"])
            recall.assert_not_called()
            contextual = self.client.post("/api/assistant/chat", json={"message": "What do you remember?"})
            self.assertIn("read the saved value back", contextual.get_json()["reply"])
            recall.assert_called_once()

    def test_validation_rejects_unrecognized_and_private_fields(self):
        for data in (
            {**self.report, "user_id": "example"},
            {**self.report, "report_id": "not-a-generated-id"},
            {**self.report, "occurred_at": "2026-12-19T03:15:00"},
        ):
            self.assertEqual(self.send(data).status_code, 422)
        self.assertIsNone(self.status()["latest_report"])
        self.assertIsNone(guardian_signal(PREFIX + '{"event":"other"}'))
