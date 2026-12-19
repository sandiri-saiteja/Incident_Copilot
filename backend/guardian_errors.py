"""Sanitized, read-only Guardian diagnostics, independent of drill outcomes."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import logging
import sqlite3
from threading import Lock, Thread

from .memory import MemoryRecord

SYNC_OPERATIONS = {
    "flutter_framework": ("Flutter framework", "Guardian reported a Flutter framework error"),
    "flutter_async": ("Flutter async", "Guardian reported an unhandled asynchronous error"),
    "create_incident": ("Incident save", "Guardian could not save an incident"),
    "append_timeline_event": ("Incident timeline", "Guardian could not update the incident timeline"),
    "resolve_incident": ("Incident resolution", "Guardian could not save the incident resolution"),
    "check_sync_setup": ("Incident sync setup", "Guardian incident sync is not configured"),
}
SYNC_REASONS = {
    "not_configured": "Guardian has no Supabase connection configured. The write was skipped.",
    "network_unavailable": "Guardian reported a network error or timeout. The write could not be confirmed.",
    "request_rejected": "Supabase reported an error for the write. Check the application's database response.",
    "unexpected_error": "Guardian could not confirm the write. The underlying cause is unknown.",
}


def diagnostic(data):
    if not isinstance(data, dict) or data.keys() != {"event", "occurred_at", "operation", "reason"}:
        return None
    if data["event"] != "incident_sync_failed":
        return None
    try:
        occurred_at = datetime.fromisoformat(data["occurred_at"].replace("Z", "+00:00"))
        if occurred_at.utcoffset() is None:
            return None
    except (TypeError, AttributeError, ValueError, OverflowError):
        return None
    operation, reason = data["operation"], data["reason"]
    if not isinstance(operation, str) or not isinstance(reason, str):
        return None
    if operation not in SYNC_OPERATIONS or reason not in SYNC_REASONS:
        return None
    location, title = SYNC_OPERATIONS[operation]
    cause = SYNC_REASONS[reason]
    evidence = "Guardian reported this sync outcome from its incident write path."
    if operation.startswith("flutter_"):
        if reason == "not_configured":
            return None
        cause = {"network_unavailable": "Network failure or timeout.",
                 "request_rejected": "Supabase rejected a request.",
                 "unexpected_error": "Unexpected application error."}[reason]
        evidence = "Guardian reported an error category without exception details."
    if operation == "check_sync_setup":
        if reason != "not_configured":
            return None
        cause = "Guardian has no Supabase connection configured."
        evidence = "Guardian ran a read-only setup check without attempting a write."
    return {
        "kind": "error",
        "service": "Guardian Android",
        "location": location,
        "title": title,
        "cause": cause,
        "evidence": evidence,
        "occurred_at": occurred_at.isoformat(),
    }


CHECKS = {
    "not_configured": "Check the Supabase URL and publishable key in the build settings. Rebuild and run the setup check.",
    "network_unavailable": "Check connectivity and the Supabase service status. Verify the original write before retrying.",
    "request_rejected": "Inspect the Supabase response, current session and database policies before retrying.",
    "unexpected_error": "Inspect the local error trace at the reported time. Confirm the affected operation before retrying.",
}


class GuardianErrors:
    """Single consumer with durable, deduplicated observations and delayed cloud retry."""
    def __init__(self, memory):
        self.memory = memory
        self.path = memory.local.memory_dir.parent / "guardian-errors.sqlite"
        self.lock = Lock()
        self.worker = None
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS errors (
                id TEXT PRIMARY KEY, operation TEXT, reason TEXT, occurred TEXT,
                state TEXT DEFAULT 'pending', source TEXT, previous TEXT,
                retry_at INTEGER DEFAULT 0)""")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=2)
        db.row_factory = sqlite3.Row
        return db

    def enqueue(self, payload, alert):
        fields = (payload["operation"], payload["reason"], alert["occurred_at"])
        key = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
        with closing(self.connect()) as db, db:
            inserted = db.execute("INSERT OR IGNORE INTO errors(id,operation,reason,occurred) VALUES(?,?,?,?)",
                                  (key, *fields)).rowcount
        self.start()
        return inserted

    def start(self):
        with self.lock:
            if self.worker and self.worker.is_alive():
                return
            self.worker = Thread(target=self._drain, daemon=True)
            self.worker.start()

    def _drain(self):
        while True:
            with self.lock, closing(self.connect()) as db:
                row = db.execute("""SELECT * FROM errors WHERE state IN ('pending','retry')
                    AND retry_at <= strftime('%s','now') ORDER BY rowid LIMIT 1""").fetchone()
                if not row:
                    self.worker = None
                    return
            try:
                self.process(row)
            except Exception:
                logging.exception("Guardian diagnostic memory unavailable")
                self.update(row, "retry", row["source"], row["previous"])

    def update(self, row, state, source, previous):
        with closing(self.connect()) as db, db:
            db.execute("""UPDATE errors SET state=?,source=?,previous=?,
                       retry_at=CAST(strftime('%s','now') AS INTEGER)+60 WHERE id=?""",
                       (state, source, previous, row["id"]))

    def process(self, row):
        op, reason = row["operation"], row["reason"]
        pattern = f"android-error-{op}-{reason}"
        scope = ("guardian", "android-diagnostics", pattern)
        key = "guardian-error-" + row["id"]
        doc = "mem-" + key
        source, previous = row["source"], row["previous"]
        if source is None:
            source, _, records, _ = self.memory.recall(*scope)
            if not records and source == "hindsight":
                records = self.memory.local.recall(*scope)
                if records:
                    source = "local"
            previous = next((r.lesson[:350] for r in records if r.id != doc and doc not in r.evidence), "")
        record = MemoryRecord(
            id=doc, service=scope[0], environment=scope[1], pattern=pattern,
            incident_id=key, summary=f"{SYNC_OPERATIONS[op][0]} reported {reason} at {row['occurred']}.",
            lesson=CHECKS[reason], evidence=[op, reason], checks_performed=[],
            outcome="guardian_error_observed", created_at=row["occurred"],
            config_at_time="", known_good_config="")
        saved = self.memory.save(record)
        state = "hindsight" if saved["hindsight"] else (
            "local" if saved["local"] and self.memory.primary_backend == "local" else "retry")
        self.update(row, state, source, previous)

    def latest(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT * FROM errors ORDER BY rowid DESC LIMIT 1").fetchone()
        if not row:
            return None
        return dict(operation=SYNC_OPERATIONS[row["operation"]][0], reason=row["reason"],
                    occurred_at=row["occurred"], state=row["state"], source=row["source"],
                    previous=row["previous"], check=CHECKS[row["reason"]])
