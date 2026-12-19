from argparse import Namespace
from tempfile import TemporaryDirectory
from backend.guardian_errors import GuardianErrors
from backend.memory import MemoryManager
import json
import os
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from werkzeug.serving import make_server

from app import app
from backend.live import AlertFeed
from guardian_bridge import PREFIX, SYNC_PACKAGE, guardian_event, run


class GuardianBridgeTests(unittest.TestCase):
    def test_forwards_only_the_expected_denial(self):
        prefix = "GUARDIAN_ULTRON "
        denied = '{"event":"protected_test_record_denied","occurred_at":"2026-12-18T14:50:00Z"}'
        event = guardian_event(prefix + denied)
        self.assertEqual(event["kind"], "security")
        self.assertEqual(event["occurred_at"], "2026-12-18T14:50:00+00:00")
        self.assertIsNone(guardian_event(denied))
        self.assertIsNone(guardian_event(prefix + denied.replace("denied", "allowed")))
        self.assertIsNone(guardian_event(prefix + denied.replace("Z", "")))
        self.assertIsNone(guardian_event(prefix + denied.replace('"2026-12-18T14:50:00Z"', "null")))

    def test_sync_events_map_only_to_fixed_portal_fields(self):
        for operation, expected_location in (
            ("create_incident", "Incident save"),
            ("append_timeline_event", "Incident timeline"),
            ("resolve_incident", "Incident resolution"),
        ):
            with self.subTest(operation=operation):
                record = {
                    "event": "incident_sync_failed",
                    "occurred_at": "2026-12-19T10:15:00Z",
                    "operation": operation,
                    "reason": "not_configured",
                }
                line = PREFIX + json.dumps(record)
                self.assertIsNone(guardian_event(line))
                event = guardian_event(line, "sync")
                self.assertEqual(event["kind"], "error")
                self.assertEqual(event["service"], "Guardian Android")
                self.assertEqual(event["location"], expected_location)
                self.assertEqual(event["occurred_at"], "2026-12-19T10:15:00+00:00")
                self.assertIn("write was skipped", event["cause"])

    def test_sync_configuration_probe_is_not_reported_as_a_write(self):
        probe = {
            "event": "incident_sync_failed",
            "occurred_at": "2026-12-19T10:15:00Z",
            "operation": "check_sync_setup",
            "reason": "not_configured",
        }
        event = guardian_event(PREFIX + json.dumps(probe), "sync")
        self.assertEqual(event["location"], "Incident sync setup")
        self.assertIn("without attempting a write", event["evidence"])
        self.assertIsNone(guardian_event(PREFIX + json.dumps({**probe, "reason": "request_rejected"}), "sync"))

    def test_sync_source_rejects_extra_fields_and_unrecognized_values(self):
        record = {
            "event": "incident_sync_failed",
            "occurred_at": "2026-12-19T10:15:00Z",
            "operation": "create_incident",
            "reason": "network_unavailable",
        }
        invalid = (
            {**record, "incident_id": "example"},
            {**record, "reason": "raw error text"},
            {**record, "operation": ["create_incident"]},
            {**record, "occurred_at": "2026-12-19T10:15:00"},
            {"event": "protected_test_record_denied", "occurred_at": record["occurred_at"]},
        )
        for payload in invalid:
            with self.subTest(payload=payload):
                self.assertIsNone(guardian_event(PREFIX + json.dumps(payload), "sync"))

    def test_sync_relay_delivers_accepted_portal_evidence(self):
        line = PREFIX + json.dumps({
            "event": "incident_sync_failed",
            "occurred_at": "2026-12-19T10:15:00Z",
            "operation": "append_timeline_event",
            "reason": "request_rejected",
        })
        logcat = MagicMock()
        logcat.__enter__.return_value = logcat
        logcat.stdout = iter(["unrelated Flutter output\n", line + "\n"])
        store = AlertFeed()
        with TemporaryDirectory() as directory, patch.dict(os.environ, INCIDENT_DATA_DIR=directory):
            errors = GuardianErrors(MemoryManager())
            with patch.dict(app.extensions, guardian_errors=errors):
                self.relay(logcat, store)
                if worker := errors.worker:
                    worker.join(5)
                self.assertEqual(errors.latest()["state"], "local")

    def relay(self, logcat, store):
        with make_server("127.0.0.1", 0, app) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with (
                    patch.dict(os.environ, ULTRON_INGEST_TOKEN="isolated-test-connector"),
                    patch("backend.live.alerts", store),
                    patch("guardian_bridge.subprocess.run",
                          return_value=SimpleNamespace(returncode=0, stdout="1234\n")) as pidof,
                    patch("guardian_bridge.subprocess.Popen", return_value=logcat) as watch,
                ):
                    run(Namespace(serial=None, port=server.server_port, once=True, source="sync"))
                self.assertEqual(pidof.call_args.args[0][-1], SYNC_PACKAGE)
                self.assertIn("1234", watch.call_args.args[0])
                alert = store.latest()
                self.assertEqual(alert["origin"], "connected-app")
                self.assertEqual(alert["location"], "Incident timeline")
                self.assertIn("Supabase reported an error", alert["cause"])
            finally:
                server.shutdown()
                worker.join(5)
