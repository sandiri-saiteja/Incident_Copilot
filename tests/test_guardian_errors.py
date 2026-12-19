from unittest.mock import Mock
import pytest

from app import app
from backend.guardian_errors import GuardianErrors
from backend.memory import MemoryManager
from backend.live import AlertFeed

URL = "/api/live/guardian-error"
HEADERS = {"Authorization": "Bearer test-guardian"}
EVENT = dict(event="incident_sync_failed", operation="create_incident",
             reason="network_unavailable", occurred_at="2026-12-19T10:00:00Z")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("INCIDENT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JARVIS_INGEST_TOKEN", "test-guardian")
    monkeypatch.setattr("backend.live.alerts", AlertFeed())
    errors = GuardianErrors(MemoryManager())
    monkeypatch.setitem(app.extensions, "guardian_errors", errors)
    return errors


def post(store, **changes):
    result = app.test_client().post(URL, json={**EVENT, **changes}, headers=HEADERS)
    assert result.status_code == 202
    if worker := store.worker:
        worker.join(4)
    assert store.worker is None
    return store.latest()


def test_duplicate_recurrence_and_scope(store):
    assert not post(store)["previous"]
    assert not post(store)["previous"]
    assert len(list(store.memory.local.memory_dir.glob("*.json"))) == 1
    assert post(store, occurred_at="2026-12-19T10:01:00Z")["previous"]
    assert not post(store, operation="flutter_framework")["previous"]
    assert not post(store, reason="request_rejected")["previous"]
    assert app.test_client().get("/api/live/guardian").json["latest_error"]["state"] == "local"


def test_allowlist_and_auth(store):
    client = app.test_client()
    assert client.post(URL, json=EVENT).status_code == 401
    for fields in (dict(raw="private"), dict(operation="unknown"), dict(occurred_at=None)):
        assert client.post(URL, json={**EVENT, **fields}, headers=HEADERS).status_code == 422
    assert store.latest() is None


def test_hindsight_retry_then_recall(store):
    memory = store.memory
    memory.primary_backend = "hindsight"
    memory.hindsight = Mock()
    memory.hindsight.recall.return_value = []
    memory.hindsight.save.return_value = False
    assert post(store)["state"] == "retry"
    record = memory.hindsight.save.call_args.args[0]
    assert record.outcome == "guardian_error_observed"
    with store.connect() as db:
        db.execute("UPDATE errors SET retry_at=0")
    db.close()
    memory.hindsight.save.return_value = True
    store.start()
    if worker := store.worker:
        worker.join(4)
    assert store.latest()["state"] == "hindsight"
    memory.hindsight.recall.return_value = [record]
    result = post(store, occurred_at="2026-12-19T10:02:00Z")
    assert result["previous"] == record.lesson
    assert result["source"] == "hindsight"
    memory.hindsight.recall.assert_called_with("guardian", "android-diagnostics",
                                              "android-error-create_incident-network_unavailable", 3)
