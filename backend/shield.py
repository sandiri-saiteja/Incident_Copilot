"""Track rate-limited blocked intake requests and retain sanitized shield lessons."""

from contextlib import closing
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import sqlite3
from threading import Lock, Thread
from time import monotonic, time_ns

from .memory import MemoryRecord


SHIELD_MEMORY_SCOPE = ("guardian", "demo", "blocked-request-shield")
ALERT_WINDOW_SECONDS = 10.0
MEMORY_COOLDOWN_SECONDS = 60.0
MAX_STORED_EVENTS = 100
RECENT_EVENTS_LIMIT = 10

REASONS = {
    "unauthorized": {
        "label": "Unauthorized request blocked",
        "default_status": 401,
        "lesson": (
            "Keep Bearer token verification enforced on intake routes and discard "
            "unauthenticated payloads before parsing."
        ),
    },
    "malformed_payload": {
        "label": "Malformed payload rejected",
        "default_status": 422,
        "lesson": (
            "Keep strict JSON Content-Type and allowlisted field validation on intake "
            "routes; never persist raw rejected payloads."
        ),
    },
    "out_of_order_recovery": {
        "label": "Unverified recovery blocked",
        "default_status": 409,
        "lesson": (
            "Require a recorded failure with a valid chronological timestamp before "
            "accepting any recovery report or saving recovery memory."
        ),
    },
}

ALLOWED_ENDPOINTS = frozenset({"/api/live/guardian", "/api/live/report"})
ALLOWED_STATUS_CODES = frozenset({400, 401, 409, 415, 422})

SCHEMA = """
    CREATE TABLE IF NOT EXISTS shield_counters (
        reason TEXT PRIMARY KEY,
        count INTEGER NOT NULL,
        last_status INTEGER NOT NULL,
        last_endpoint TEXT NOT NULL,
        last_blocked_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS shield_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        reason TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        status INTEGER NOT NULL,
        occurred_at TEXT NOT NULL,
        suppressed_count INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS shield_memory_jobs (
        job_id TEXT PRIMARY KEY,
        reason TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        status INTEGER NOT NULL,
        count INTEGER NOT NULL,
        occurred_at TEXT NOT NULL,
        state TEXT NOT NULL
    );
"""

logger = logging.getLogger(__name__)


def shield_db_path():
    directory = os.environ.get("INCIDENT_DATA_DIR") or Path(__file__).resolve().parent.parent / "data"
    return Path(directory) / "shield.sqlite3"


def _sanitize_event(reason, endpoint, status):
    if reason not in REASONS:
        raise ValueError("Unsupported shield rejection category.")
    safe_endpoint = endpoint if endpoint in ALLOWED_ENDPOINTS else "(intake)"
    safe_status = status if status in ALLOWED_STATUS_CODES else REASONS[reason]["default_status"]
    return reason, safe_endpoint, safe_status


def _build_summary(reason, status, endpoint, count):
    noun = "request" if count == 1 else "requests"
    if reason == "unauthorized":
        return (
            f"NMS blocked {count} unauthorized intake {noun} (HTTP {status}) on "
            f"{endpoint}. Credentials and request bodies were discarded."
        )
    if reason == "malformed_payload":
        return (
            f"NMS rejected {count} malformed or unsupported intake {noun} (HTTP {status}) "
            f"on {endpoint}. Raw request bodies were discarded."
        )
    return (
        f"NMS blocked {count} out-of-order or unmatched recovery {noun} (HTTP {status}) "
        f"on {endpoint}."
    )


class RequestShield:
    """Rate-limited counter and sanitized memory queue for rejected intake requests."""

    def __init__(
        self,
        alert_window_seconds=ALERT_WINDOW_SECONDS,
        memory_cooldown_seconds=MEMORY_COOLDOWN_SECONDS,
        clock=monotonic,
    ):
        self.lock = Lock()
        self.alert_window_seconds = float(alert_window_seconds)
        self.memory_cooldown_seconds = float(memory_cooldown_seconds)
        self._clock = clock
        self._last_alert_at = {}
        self._last_event_row = {}
        self._last_memory_at = {}
        self._last_any_block = None
        self.memory_worker = None

    def record(self, reason, endpoint, status, memory=None):
        """Record a sanitized blocked request metadata event without raw bodies or tokens."""
        reason, safe_endpoint, safe_status = _sanitize_event(reason, endpoint, status)
        now_mono = self._clock()
        now_iso = datetime.now(timezone.utc).isoformat()
        queued_job = False
        path = shield_db_path()

        with self.lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as database, database:
                database.executescript(SCHEMA)
                database.execute(
                    """
                    INSERT INTO shield_counters (reason, count, last_status, last_endpoint, last_blocked_at)
                    VALUES (?, 1, ?, ?, ?)
                    ON CONFLICT(reason) DO UPDATE SET
                        count = count + 1,
                        last_status = excluded.last_status,
                        last_endpoint = excluded.last_endpoint,
                        last_blocked_at = excluded.last_blocked_at
                    """,
                    (reason, safe_status, safe_endpoint, now_iso),
                )
                count = database.execute(
                    "SELECT count FROM shield_counters WHERE reason = ?", (reason,),
                ).fetchone()[0]

                last_alert = self._last_alert_at.get(reason)
                last_row = self._last_event_row.get(reason)
                in_alert_window = (
                    last_alert is not None
                    and last_row is not None
                    and (now_mono - last_alert) < self.alert_window_seconds
                )
                if in_alert_window:
                    database.execute(
                        "UPDATE shield_events SET suppressed_count = suppressed_count + 1 WHERE id = ?",
                        (last_row,),
                    )
                else:
                    cursor = database.execute(
                        """
                        INSERT INTO shield_events (reason, endpoint, status, occurred_at, suppressed_count)
                        VALUES (?, ?, ?, ?, 0)
                        """,
                        (reason, safe_endpoint, safe_status, now_iso),
                    )
                    self._last_alert_at[reason] = now_mono
                    self._last_event_row[reason] = cursor.lastrowid
                    database.execute(
                        """
                        DELETE FROM shield_events
                        WHERE id NOT IN (SELECT id FROM shield_events ORDER BY id DESC LIMIT ?)
                        """,
                        (MAX_STORED_EVENTS,),
                    )

                self._last_any_block = now_mono

                if memory is not None:
                    last_memory = self._last_memory_at.get(reason)
                    if last_memory is None or (now_mono - last_memory) >= self.memory_cooldown_seconds:
                        job_id = f"shield-{reason}-{time_ns()}"
                        database.execute(
                            """
                            INSERT INTO shield_memory_jobs (job_id, reason, endpoint, status, count, occurred_at, state)
                            VALUES (?, ?, ?, ?, ?, ?, 'pending')
                            """,
                            (job_id, reason, safe_endpoint, safe_status, count, now_iso),
                        )
                        self._last_memory_at[reason] = now_mono
                        queued_job = True

        if queued_job and memory is not None:
            self.start_memory_worker(memory)

    def start_memory_worker(self, memory):
        if memory is None:
            return
        path = shield_db_path()
        with self.lock:
            if self.memory_worker is not None or not path.is_file():
                return
            with closing(sqlite3.connect(path)) as database, database:
                database.executescript(SCHEMA)
                pending = database.execute(
                    "SELECT 1 FROM shield_memory_jobs WHERE state = 'pending' LIMIT 1",
                ).fetchone()
            if pending:
                self.memory_worker = Thread(target=self._retain_jobs, args=(path, memory), daemon=True)
                self.memory_worker.start()

    def _retain_jobs(self, path, memory):
        try:
            while True:
                with self.lock, closing(sqlite3.connect(path)) as database:
                    job = database.execute(
                        """
                        SELECT job_id, reason, endpoint, status, count, occurred_at
                        FROM shield_memory_jobs
                        WHERE state = 'pending'
                        ORDER BY rowid LIMIT 1
                        """
                    ).fetchone()
                    if job is None:
                        self.memory_worker = None
                        return
                job_id, reason, endpoint, status, count, occurred_at = job
                meta = REASONS.get(reason)
                if meta is None:
                    state = "unavailable"
                else:
                    service, environment, pattern = SHIELD_MEMORY_SCOPE
                    record = MemoryRecord(
                        id=job_id,
                        service=service,
                        environment=environment,
                        pattern=pattern,
                        incident_id=job_id,
                        summary=_build_summary(reason, status, endpoint, count),
                        lesson=meta["lesson"],
                        evidence=["shield-policy-enforced", f"http-{status}", endpoint],
                        checks_performed=[f"blocked {reason}", "raw payload discarded"],
                        outcome="shielded_blocked_requests",
                        created_at=occurred_at,
                        config_at_time="",
                        known_good_config="",
                    )
                    try:
                        saved = memory.save(record)
                    except Exception:
                        logger.warning("Could not retain shield memory record")
                        saved = {}
                    state = (
                        "hindsight" if saved.get("hindsight")
                        else "local" if saved.get("local")
                        else "unavailable"
                    )
                with self.lock, closing(sqlite3.connect(path)) as database, database:
                    database.execute(
                        "UPDATE shield_memory_jobs SET state = ? WHERE job_id = ?",
                        (state, job_id),
                    )
        except sqlite3.Error:
            logger.warning("Could not update shield memory status")
            with self.lock:
                self.memory_worker = None

    def status(self):
        with self.lock:
            total_blocked = 0
            by_reason = {
                key: {
                    "label": meta["label"],
                    "status": meta["default_status"],
                    "count": 0,
                    "last_endpoint": None,
                    "last_blocked_at": None,
                    "memory": None,
                }
                for key, meta in REASONS.items()
            }
            recent_events = []
            path = shield_db_path()
            if path.is_file():
                try:
                    with closing(sqlite3.connect(path)) as database:
                        database.row_factory = sqlite3.Row
                        for row in database.execute("SELECT * FROM shield_counters"):
                            if row["reason"] not in by_reason:
                                continue
                            count = int(row["count"])
                            total_blocked += count
                            by_reason[row["reason"]].update({
                                "status": int(row["last_status"]),
                                "count": count,
                                "last_endpoint": row["last_endpoint"],
                                "last_blocked_at": row["last_blocked_at"],
                            })
                        for row in database.execute(
                            """
                            SELECT reason, state
                            FROM shield_memory_jobs
                            WHERE rowid IN (SELECT MAX(rowid) FROM shield_memory_jobs GROUP BY reason)
                            """
                        ):
                            if row["reason"] in by_reason:
                                by_reason[row["reason"]]["memory"] = row["state"]
                        for row in database.execute(
                            "SELECT reason, endpoint, status, occurred_at, suppressed_count "
                            "FROM shield_events ORDER BY id DESC LIMIT ?",
                            (RECENT_EVENTS_LIMIT,),
                        ):
                            reason = row["reason"]
                            if reason not in REASONS:
                                continue
                            recent_events.append({
                                "reason": reason,
                                "label": REASONS[reason]["label"],
                                "endpoint": row["endpoint"],
                                "status": int(row["status"]),
                                "occurred_at": row["occurred_at"],
                                "suppressed_count": int(row["suppressed_count"]),
                                "memory": by_reason[reason]["memory"],
                            })
                except sqlite3.OperationalError:
                    pass

            active_alert = (
                self._last_any_block is not None
                and (self._clock() - self._last_any_block) < self.alert_window_seconds
            )
            return {
                "total_blocked": total_blocked,
                "active_alert": active_alert,
                "window_seconds": self.alert_window_seconds,
                "memory_cooldown_seconds": self.memory_cooldown_seconds,
                "by_reason": by_reason,
                "latest_event": recent_events[0] if recent_events else None,
                "recent_events": recent_events,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
