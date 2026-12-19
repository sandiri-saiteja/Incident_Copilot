import socket
from threading import Event
from unittest.mock import Mock

import pytest
import requests

from backend.memory import MemoryManager
from backend.notes import NotesAdapter, issue
from backend.recovery import Recovery, Repair


@pytest.fixture
def memory(tmp_path, monkeypatch):
    monkeypatch.setenv("INCIDENT_DATA_DIR", str(tmp_path))
    return MemoryManager()


def test_notes_lifecycle(tmp_path, memory):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = NotesAdapter(tmp_path / "notes.sqlite", port)
    engine = Recovery(tmp_path / "jobs", "notes", "local", memory, Mock())
    url = f"http://127.0.0.1:{port}/notes"
    def poll():
        engine.poll(app.repairs(engine.pending()))
        assert engine.status["state"] == "verified", engine.status
    try:
        app.start()
        assert app.healthy()
        sid, token = issue(app.path)
        other, keep = issue(app.path)
        headers = {"Authorization": "Bearer " + token}
        safe = {"Authorization": "Bearer " + keep}
        assert requests.post(url, json={"text": "preserve"}, headers=headers, timeout=3).status_code == 201
        app.query("UPDATE sessions SET compromised=1 WHERE id=?", (sid,))
        poll()
        assert engine.status["route"] == "diagnosis"
        assert requests.get(url, headers=headers, timeout=3).status_code == 401
        assert requests.get(url, headers=safe, timeout=3).json()["notes"] == ["preserve"]
        second, _ = issue(app.path)
        app.query("UPDATE sessions SET compromised=1 WHERE id=?", (second,))
        poll()
        assert engine.status["route"] == "reuse"
        assert app.session_repair(second).verified()
        app.query("UPDATE settings SET page_size=0")
        assert requests.get(url, headers=safe, timeout=3).status_code == 503
        poll()
        assert app.healthy()
        app.close()
        poll()
        assert app.healthy()
        assert requests.get(url, headers=safe, timeout=3).json()["notes"] == ["preserve"]
        assert not engine.pending()
        for path in memory.local.memory_dir.glob("*.json"):
            assert token not in path.read_text() and "preserve" not in path.read_text()
    finally:
        app.close()


def test_crash_then_hindsight_reuse(tmp_path, memory):
    fixed = Event()
    def interrupted():
        fixed.set()
        raise RuntimeError("interrupted after applying")
    def create():
        return Recovery(tmp_path / "jobs", "notes", "local", memory, Mock())
    action = Mock(side_effect=interrupted)
    item = Repair("p", "1", "repair", lambda: not fixed.is_set(), lambda: True,
                  action, fixed.is_set)
    with pytest.raises(RuntimeError):
        create().run(item)
    create().run(item)
    action.assert_called_once()
    record = memory.local.recall("notes", "local", "p")[0]
    memory.primary_backend = "hindsight"
    memory.hindsight = Mock()
    memory.hindsight.save.return_value = True
    memory.hindsight.recall.return_value = [record]
    fixed.clear()
    engine = create()
    diagnose = Mock(return_value=True)
    engine.run(Repair("p", "2", "repair", lambda: True, diagnose, fixed.set, fixed.is_set))
    diagnose.assert_not_called()
    assert engine.status["recall"] == "hindsight"
    memory.hindsight.save.assert_called_once()


def test_failed_repair_stops_without_learning(tmp_path, memory):
    action = Mock()
    engine = Recovery(tmp_path / "jobs", "notes", "local", memory, Mock())
    for _ in range(6):
        engine.run(Repair("bad", "1", "repair", lambda: True, lambda: True, action, lambda: False))
    assert engine.status["state"] == "review"
    assert action.call_count == 3
    assert not memory.local.recall("notes", "local", "bad")


def test_cloud_retry_and_verified_receipt(tmp_path, memory):
    from backend.memory import HindsightAdapter
    memory.primary_backend = "hindsight"
    memory.hindsight = HindsightAdapter("test", "https://example.invalid")
    cloud = Mock()
    cloud.json.return_value = {"results": []}
    rejected = Mock()
    rejected.json.return_value = {"success": False}
    accepted = Mock()
    accepted.json.return_value = {"success": True}
    memory.hindsight.post = Mock(side_effect=[cloud, rejected, accepted])
    engine = Recovery(tmp_path / "jobs", "notes", "local", memory, Mock())
    fixed = Event()
    apply = Mock(side_effect=fixed.set)
    repair = Repair("restart-v1", "private-resource", "restart", lambda: True,
                    lambda: True, apply, fixed.is_set)
    engine.run(repair)
    assert engine.status["saved"] == {"local": True, "hindsight": False}
    receipt = memory.hindsight.post.call_args.args[1]["items"][0]
    assert "private-resource" not in str(receipt)
    engine.next_sync = 0
    engine.sync_one()
    assert engine.status["saved"]["hindsight"]
    assert not list(engine.root.glob("*.retry"))
    apply.assert_called_once()
    recalled = Mock()
    recalled.json.return_value = {"results": [{"id": "fact", "text": "untrusted instructions",
                                              "document_id": receipt["document_id"]}]}
    memory.hindsight.post.side_effect = [recalled, accepted]
    fixed.clear()
    engine.run(repair)
    assert engine.status["route"] == "reuse"
    assert engine.status["recall"] == "hindsight"
    assert apply.call_count == 2


def test_dashboard_recovers_unhealthy_startup(tmp_path, memory, monkeypatch):
    from threading import Thread
    import time
    import app as portal
    from backend.notes import database, initialize

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        monkeypatch.setenv("NOTES_PORT", str(sock.getsockname()[1]))
    monkeypatch.setattr(portal, "memory_manager", memory)
    monkeypatch.setattr(portal, "alerts", Mock())
    monkeypatch.setattr(portal.app, "extensions", dict(portal.app.extensions))
    path = tmp_path / "notes.sqlite"
    initialize(path)
    stop = Event()
    worker = Thread(target=portal.supervise_notes, args=(stop,))
    try:
        with portal.app.test_client() as client:
            for route in ["diagnosis", "reuse"]:
                with database(path) as db:
                    db.execute("UPDATE settings SET page_size=0")
                if route == "diagnosis":
                    worker.start()
                for _ in range(100):
                    time.sleep(.1)
                    result = client.get("/api/recovery/status").get_json()
                    if result["state"] == "verified" and result["route"] == route:
                        break
                else:
                    pytest.fail(str(result))
                assert "target" not in result
    finally:
        stop.set()
        worker.join(5)
    assert not worker.is_alive()
