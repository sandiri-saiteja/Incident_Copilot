"""Stream observed application errors to the local incident console."""

from collections import deque
from datetime import datetime, timezone
from hmac import compare_digest
import json
import os
import sqlite3
from threading import Condition
from time import time_ns

from flask import Blueprint, Response, current_app, request
from werkzeug.exceptions import BadRequest, ServiceUnavailable, UnsupportedMediaType

from .guardian_drill import GuardianDrill, parse_guardian_signal
from .shield import RequestShield
from .guardian_errors import diagnostic


class CheckoutDependencyUnavailable(ServiceUnavailable):
    description = "The checkout simulator’s payment dependency did not respond."


class AlertFeed:
    """Bounded, thread-safe stream of alerts for connected browsers."""

    def __init__(self):
        self._alerts = deque(maxlen=50)
        self._condition = Condition()
        self._initial_id = time_ns() // 1000
        self._last_id = self._initial_id

    def publish(self, alert):
        with self._condition:
            self._last_id += 1
            self._alerts.append((self._last_id, alert))
            self._condition.notify_all()

    def latest(self):
        """Return an independent snapshot of the latest observed fault."""
        with self._condition:
            return self._alerts[-1][1].copy() if self._alerts else None

    def _after(self, cursor):
        return [(number, alert) for number, alert in self._alerts if number > cursor]

    def events(self, last_id, include_history=False):
        with self._condition:
            from_this_process = last_id is not None and self._initial_id <= last_id <= self._last_id
            history_gap = self._alerts and from_this_process and last_id < self._alerts[0][0] - 1
            history = None
            if include_history and (not from_this_process or history_gap):
                history = [alert for _, alert in self._alerts]
                from_this_process = False
            cursor = last_id if from_this_process else self._last_id
        yield ": connected\n\n"
        if history is not None:
            yield f"id: {cursor}\nevent: history\ndata: {json.dumps(history, separators=(',', ':'))}\n\n"
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._last_id > cursor, timeout=15)
                batch = self._after(cursor)
            if not batch:
                yield ": heartbeat\n\n"
                continue
            for number, alert in batch:
                cursor = number
                payload = json.dumps(alert, separators=(",", ":"))
                yield f"id: {number}\nevent: fault\ndata: {payload}\n\n"


alerts = AlertFeed()
guardian_drill = GuardianDrill()
shield = RequestShield()
live = Blueprint("live", __name__)


@live.get("/api/live/events")
def live_events():
    last_id = request.headers.get("Last-Event-ID", "")
    cursor = int(last_id) if last_id.isascii() and last_id.isdigit() and len(last_id) <= 16 else None
    return Response(
        alerts.events(cursor, include_history=request.args.get("history") == "1"),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )


@live.post("/api/demo/checkout")
def demo_checkout():
    """Fail a controlled checkout request to exercise the real alert path."""
    if not request.is_json:
        raise UnsupportedMediaType("The checkout simulator expects a JSON request.")
    raise CheckoutDependencyUnavailable()


REPORT_TEXT_LIMITS = {"title": 120, "service": 80, "location": 160, "cause": 240, "evidence": 240}
REQUIRED_REPORT_TEXT = {"title", "service", "location"}
REPORT_FIELDS = {*REPORT_TEXT_LIMITS, "kind", "code", "occurred_at"}


def parse_report(payload):
    if not isinstance(payload, dict) or payload.keys() - REPORT_FIELDS:
        raise ValueError("Expected a JSON object containing only supported event fields.")

    kind = payload.get("kind", "error")
    if kind not in ("error", "security"):
        raise ValueError("kind must be error or security.")
    alert = {"kind": kind, "origin": "connected-app"}
    for field, limit in REPORT_TEXT_LIMITS.items():
        if field not in payload and field not in REQUIRED_REPORT_TEXT:
            continue
        value = payload.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > limit or not value.isprintable():
            raise ValueError(f"{field} must be one line of text of at most {limit} characters.")
        alert[field] = value.strip()

    if "code" in payload:
        code = payload["code"]
        if type(code) is not int or not 400 <= code <= 599:
            raise ValueError("code must be an HTTP status from 400 to 599.")
        alert["code"] = code

    occurred = datetime.now(timezone.utc)
    if "occurred_at" in payload:
        timestamp = payload["occurred_at"]
        try:
            occurred = datetime.fromisoformat(timestamp)
            if occurred.utcoffset() is None:
                raise ValueError
            occurred = occurred.astimezone(timezone.utc)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("occurred_at must be an ISO 8601 timestamp with a timezone.") from None
    alert["occurred_at"] = occurred.isoformat()
    alert.setdefault("cause", "Cause unknown. Check the source app for this event.")
    alert.setdefault("evidence", "Reported by the connected app.")
    return alert


def _record_block(reason, endpoint, status):
    try:
        shield.record(reason, endpoint, status, current_app.extensions.get("nms_memory"))
    except (OSError, sqlite3.Error):
        current_app.logger.warning("Shield metrics could not be recorded.")


def intake_error(endpoint):
    token = os.environ.get("ULTRON_INGEST_TOKEN", "").strip()
    if not token:
        return {"error": "Event intake is disabled."}, 404
    authorization = request.headers.get("Authorization", "")
    if not compare_digest(authorization.encode("utf-8"), f"Bearer {token}".encode("utf-8")):
        _record_block("unauthorized", endpoint, 401)
        return {"error": "A valid event intake token is required."}, 401
    if not request.is_json:
        _record_block("malformed_payload", endpoint, 415)
        raise UnsupportedMediaType("Send a JSON object containing the event.")
    return None


@live.get("/api/live/guardian")
def guardian_status():
    status = guardian_drill.status()
    store = current_app.extensions.get("guardian_errors")
    if store:
        status["latest_error"] = store.latest()
    return status, 200, {"Cache-Control": "no-store"}


@live.post("/api/live/guardian-error")
def guardian_error():
    failure = intake_error("/api/live/guardian-error")
    if failure:
        return failure
    payload = request.get_json(silent=True)
    report = diagnostic(payload)
    if not report:
        return {"error": "Invalid Guardian diagnostic."}, 422
    alert = parse_report(report)
    if current_app.extensions["guardian_errors"].enqueue(payload, alert):
        alerts.publish(alert)
    return {"accepted": True}, 202


@live.get("/api/live/shield")
def shield_status():
    return shield.status(), 200, {"Cache-Control": "no-store"}


@live.post("/api/live/guardian")
def guardian_signal():
    endpoint = "/api/live/guardian"
    failure = intake_error(endpoint)
    if failure:
        return failure
    try:
        payload = request.get_json()
    except BadRequest:
        _record_block("malformed_payload", endpoint, 400)
        return {"error": "Send a valid JSON object."}, 400
    try:
        guardian_drill.record(
            parse_guardian_signal(payload), alerts.publish, current_app.extensions["nms_memory"]
        )
    except ValueError as error:
        _record_block("malformed_payload", endpoint, 422)
        return {"error": str(error)}, 422
    except LookupError as error:
        _record_block("out_of_order_recovery", endpoint, 409)
        return {"error": str(error)}, 409
    return {"accepted": True}, 202


@live.post("/api/live/report")
def report_live_event():
    """Accept a structured error or defensive security event from an owned app."""
    endpoint = "/api/live/report"
    failure = intake_error(endpoint)
    if failure:
        return failure
    try:
        payload = request.get_json()
    except BadRequest:
        _record_block("malformed_payload", endpoint, 400)
        return {"error": "Send a valid JSON object."}, 400
    try:
        alert = parse_report(payload)
    except ValueError as error:
        _record_block("malformed_payload", endpoint, 422)
        return {"error": str(error)}, 422
    alerts.publish(alert)
    return {"accepted": True}, 202


def observe_error(error, incoming, status):
    checkout_fault = isinstance(error, CheckoutDependencyUnavailable)
    original = getattr(error, "original_exception", None)
    route = incoming.url_rule.rule if incoming.url_rule else "(unmatched route)"
    alerts.publish({
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "code": status,
        "title": "Checkout service unavailable" if checkout_fault else "Application request failed",
        "service": "Checkout simulator" if checkout_fault else "Incident Copilot",
        "location": f"{incoming.method} {route}",
        "cause": (
            CheckoutDependencyUnavailable.description
            if checkout_fault else "Cause unknown. Check the application logs for this request."
        ),
        "evidence": (
            "Payment dependency timeout reported by the simulator."
            if checkout_fault else f"Application recorded HTTP {status}"
            + (f" ({type(original).__name__})." if original else ".")
        ),
    })
