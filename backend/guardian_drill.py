"""Validate Guardian debug events and store the controlled drill outcomes."""

from contextlib import closing
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock, Thread
from time import monotonic

from .memory import MemoryRecord


HEARTBEAT = "guardian_heartbeat"
FAILED = "guardian_drill_failed"
RECOVERED = "guardian_drill_recovered"
REASON = "The drill deliberately failed the first sample sync before saving any record."
FIX = "Guardian retried the sample sync and read the saved value back from its local test store."
MEMORY_SCOPE = ("guardian", "demo", "controlled-sync-recovery")
CREATE_REPORTS = """
    CREATE TABLE IF NOT EXISTS reports (
        report_id TEXT PRIMARY KEY,
        occurred_at TEXT NOT NULL,
        recovered_at TEXT,
        reason TEXT NOT NULL,
        fix TEXT
    )
"""
CREATE_MEMORY_JOBS = """
    CREATE TABLE IF NOT EXISTS guardian_memory_jobs (
        report_id TEXT PRIMARY KEY,
        state TEXT NOT NULL
    )
"""
logger = logging.getLogger(__name__)


def parse_guardian_signal(payload):
    if not isinstance(payload, dict):
        raise ValueError("Expected a Guardian diagnostic object.")
    event = payload.get("event")
    fields = {"event", "occurred_at"}
    if event in (FAILED, RECOVERED):
        fields.add("report_id")
    elif event != HEARTBEAT:
        raise ValueError("Unrecognized Guardian diagnostic event.")
    if payload.keys() != fields:
        raise ValueError("Unexpected Guardian diagnostic fields.")
    timestamp = payload["occurred_at"]
    try:
        if not isinstance(timestamp, str) or len(timestamp) > 40:
            raise ValueError
        occurred = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if occurred.utcoffset() is None:
            raise ValueError
        timestamp = occurred.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValueError("Guardian diagnostics require a valid timestamp with a timezone.") from None
    report_id = payload.get("report_id")
    if "report_id" in fields and (
        not isinstance(report_id, str) or re.fullmatch(r"[0-9]{12,20}", report_id) is None
    ):
        raise ValueError("Invalid Guardian drill report identifier.")
    return {"event": event, "occurred_at": timestamp, **({"report_id": report_id} if report_id else {})}


def report_path():
    directory = os.environ.get("INCIDENT_DATA_DIR") or Path(__file__).resolve().parent.parent / "data"
    return Path(directory) / "guardian-drill.sqlite3"


class GuardianDrill:
    def __init__(self):
        self.lock = Lock()
        self.last_seen = None
        self.last_heartbeat = None
        self.memory_worker = None

    def record(self, payload, publish, memory):
        event = payload["event"]
        now = payload["occurred_at"]
        with self.lock:
            if event == HEARTBEAT:
                self.last_seen = now
                self.last_heartbeat = monotonic()
                return

            report_id = payload["report_id"]
            path = report_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as database, database:
                database.execute(CREATE_REPORTS)
                database.execute(CREATE_MEMORY_JOBS)
                if event == FAILED:
                    changed = database.execute(
                        "INSERT OR IGNORE INTO reports (report_id, occurred_at, reason) VALUES (?, ?, ?)",
                        (report_id, now, REASON),
                    ).rowcount
                else:
                    existing = database.execute(
                        "SELECT occurred_at, recovered_at FROM reports WHERE report_id = ?", (report_id,),
                    ).fetchone()
                    if not existing:
                        raise LookupError("The drill failure must arrive before recovery.")
                    if now < existing[0]:
                        raise LookupError("The recovery time precedes the drill failure.")
                    changed = database.execute(
                        "UPDATE reports SET recovered_at = ?, fix = ? WHERE report_id = ? AND recovered_at IS NULL",
                        (now, FIX, report_id),
                    ).rowcount
                    if changed:
                        database.execute(
                            "INSERT INTO guardian_memory_jobs VALUES (?, 'pending')", (report_id,)
                        )
            if changed:
                publish({
                    "origin": "guardian-drill",
                    "kind": "recovery" if event == RECOVERED else "error",
                    "service": "Guardian sync drill",
                    "location": "Local sample sync",
                    "title": (
                        "Guardian sync drill recovered" if event == RECOVERED
                        else "Guardian sync drill paused a sample write"
                    ),
                    "cause": REASON,
                    "evidence": FIX if event == RECOVERED else "The controlled drill will retry the sample write.",
                    "occurred_at": now,
                })
        if event == RECOVERED:
            self.start_memory_worker(memory)

    def start_memory_worker(self, memory):
        path = report_path()
        with self.lock:
            if self.memory_worker is not None or not path.is_file():
                return
            with closing(sqlite3.connect(path)) as database, database:
                database.execute(CREATE_REPORTS)
                database.execute(CREATE_MEMORY_JOBS)
                pending = database.execute(
                    "SELECT 1 FROM guardian_memory_jobs WHERE state = 'pending' LIMIT 1"
                ).fetchone()
            if pending:
                self.memory_worker = Thread(target=self._retain_reports, args=(path, memory), daemon=True)
                self.memory_worker.start()

    def _retain_reports(self, path, memory):
        try:
            while True:
                with self.lock, closing(sqlite3.connect(path)) as database:
                    job = database.execute(
                        """
                        SELECT reports.report_id, reports.recovered_at
                        FROM guardian_memory_jobs JOIN reports USING (report_id)
                        WHERE state = 'pending'
                        ORDER BY guardian_memory_jobs.rowid LIMIT 1
                        """
                    ).fetchone()
                    if job is None:
                        self.memory_worker = None
                        return
                report_id, recovered_at = job
                service, environment, pattern = MEMORY_SCOPE
                record = MemoryRecord(
                    id=f"guardian-recovery-{report_id}", service=service, environment=environment,
                    pattern=pattern, incident_id=f"guardian-drill-{report_id}", summary=REASON,
                    lesson=FIX, evidence=["controlled-failure", "successful-sample-read-back"],
                    checks_performed=["local sample retry", "local sample read-back"],
                    outcome="verified_synthetic_recovery", created_at=recovered_at,
                    config_at_time="", known_good_config="",
                )
                try:
                    saved = memory.save(record)
                except Exception:
                    logger.warning("Could not retain Guardian drill memory")
                    saved = {}
                state = "hindsight" if saved.get("hindsight") else "local" if saved.get("local") else "unavailable"
                with self.lock, closing(sqlite3.connect(path)) as database, database:
                    database.execute(
                        "UPDATE guardian_memory_jobs SET state = ? WHERE report_id = ?", (state, report_id)
                    )
        except sqlite3.Error:
            logger.warning("Could not update Guardian drill memory status")
            with self.lock:
                self.memory_worker = None

    def status(self):
        with self.lock:
            latest = None
            path = report_path()
            if path.is_file():
                with closing(sqlite3.connect(path)) as database:
                    database.row_factory = sqlite3.Row
                    row = database.execute(
                        """
                        SELECT reports.*, guardian_memory_jobs.state AS memory
                        FROM reports LEFT JOIN guardian_memory_jobs USING (report_id)
                        ORDER BY reports.rowid DESC LIMIT 1
                        """
                    ).fetchone()
                if row:
                    latest = dict(row)
                    latest["status"] = "recovered" if latest["recovered_at"] else "failed"
            return {
                "online": self.last_heartbeat is not None and monotonic() - self.last_heartbeat < 4,
                "last_seen": self.last_seen,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "latest_report": latest,
            }
