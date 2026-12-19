"""Read-only Ultron conversation endpoint for Incident Copilot."""

import re
from typing import Optional
from flask import Blueprint, current_app, request, jsonify
from werkzeug.exceptions import BadRequest

from .models import Incident
from .intelligence import Jarvis, Unavailable
from .openjarvis import scope_for
from .guardian_drill import MEMORY_SCOPE
from .shield import SHIELD_MEMORY_SCOPE
from .live import alerts as live_alerts


assistant_bp = Blueprint("assistant", __name__)
CONTEXTUAL_MEMORY_QUESTIONS = {
    "memory",
    "what do you remember",
    "what do you recall",
    "what lesson was saved",
    "what do you remember about this drill",
}

# Topic keywords for routing
TOPIC_KEYWORDS = {
    "cause": ("cause", "caused", "why", "reason", "because", "how did it happen", "how it happened"),
    "error_time": ("time", "when", "timestamp"),
    "recalled_memory": ("memory", "recall", "recalled", "remember", "hindsight", "lesson", "similar"),
    "next_check": ("check", "verify", "investigate"),
    "source": ("source", "from", "origin", "where"),
    "incident_replay": ("replay", "incident", "timeline", "history", "what happened"),
    "alert_status": ("alert", "status", "live", "current", "now"),
}

# Incident registry - will be populated by app.py
_incidents: dict[str, Incident] = {}
_incidents_lock = None  # Will be set by app.py


def set_incidents(incidents_dict, lock):
    """Set the incident registry reference from app.py."""
    global _incidents, _incidents_lock
    _incidents = incidents_dict
    _incidents_lock = lock


def get_incident(incident_id: Optional[str]) -> Optional[Incident]:
    """Get incident by ID from registry."""
    if not incident_id:
        return None
    with _incidents_lock:
        return _incidents.get(incident_id)


def get_latest_alert() -> Optional[dict]:
    """Get the latest alert from live feed."""
    try:
        return live_alerts.latest()
    except Exception:
        pass
    return None


def detect_topic(message: str, current_topic: Optional[str]) -> str:
    """Detect topic from message or use current topic."""
    message_lower = message.lower().strip()
    if message_lower.startswith(("why", "how did")) or message_lower.rstrip("?! ") == "how":
        return "cause"

    # Handle contextual follow-ups like "why?" with supplied topic
    if current_topic and message_lower in ("why?", "why", "how?", "what?", "explain", "tell me more", "how did it happen?"):
        return current_topic

    # Check for topic keywords
    for topic, keywords in TOPIC_KEYWORDS.items():
        for keyword in keywords:
            if re.search(rf"\b{re.escape(keyword)}\b", message_lower):
                return topic

    # Default topic
    return "general"


def format_alert_reply(alert: dict, topic: str) -> str:
    """Format reply about latest alert based on topic."""
    code = alert.get("code")
    status = f" HTTP {code}." if code is not None else ""
    if topic == "alert_status":
        return f"Latest alert: {alert.get('title', 'Unknown')} at {alert.get('occurred_at', 'unknown time')}.{status}"
    elif topic == "error_time":
        return f"The error occurred at {alert.get('occurred_at', 'unknown time')}."
    elif topic == "source":
        return f"Source: {alert.get('service', 'Unknown')} at {alert.get('location', 'unknown location')}."
    elif topic == "cause":
        if alert.get("origin") == "guardian-drill" and alert.get("kind") == "recovery":
            return f"{alert['cause']} {alert['evidence']}"
        return alert.get("cause") or "Cause unknown. Check the application logs for this request."
    elif topic == "next_check":
        if alert.get("origin") == "guardian-drill":
            return "Check the saved Guardian recovery report for the failed attempt and verified retry."
        if alert.get("origin") == "connected-app":
            return "Check the source app's records for the reported time and screen. Verify the account's access if the event concerns permissions."
        if alert.get("location", "").endswith("/api/demo/checkout"):
            return "Check the payment dependency timeout and checkout error logs at the observed time."
        return "Check source logs at the alert time and verify the reported symptom."
    elif topic == "incident_replay":
        evidence = alert.get('evidence', 'No evidence recorded.')
        return f"Incident replay: {alert.get('title', 'Unknown')} at {alert.get('occurred_at', 'unknown time')}. Evidence: {evidence}"
    elif topic == "recalled_memory":
        return "No recalled memory available for live alerts. Use an incident ID to access replay memory."
    else:
        return f"Alert: {alert.get('title', 'Unknown')} at {alert.get('occurred_at', 'unknown time')}.{status} {alert.get('cause', 'Cause unknown.')}"


def format_incident_reply(incident: Incident, topic: str) -> str:
    """Format reply about incident based on topic."""
    if topic == "alert_status":
        return f"Incident {incident.id}: {incident.title}. Status: {incident.status}. Risk: {incident.risk}."
    elif topic == "error_time":
        first_event = incident.timeline[0] if incident.timeline else None
        if first_event:
            return f"Incident started at {first_event.time} with: {first_event.title}."
        return "No timeline events recorded."
    elif topic == "source":
        first_event = incident.timeline[0] if incident.timeline else None
        if first_event:
            return f"Source: {first_event.source}. {first_event.detail}"
        return "No source information available."
    elif topic == "cause":
        # Look for security/compromise events (signals indicating confirmed compromise)
        for event in incident.timeline:
            if event.kind == "security" or (event.kind == "signal" and "compromise" in event.title.lower()):
                return f"The root cause is unconfirmed. The timeline shows {event.title}. {event.detail}"
        return "Cause under investigation. Check timeline events for signals."
    elif topic == "next_check":
        # Use policy engine for next check
        scenario_id = incident.scenario_id
        # We'd need the scenario, but we can use the incident's next_check field
        return f"Next check: {incident.next_check}"
    elif topic == "incident_replay":
        events_summary = "; ".join([
            f"[{e.time.split('T')[1].split('.')[0]}] {e.title}: {e.detail}"
            for e in incident.timeline[-5:]
        ])
        return f"Recent timeline: {events_summary}" if events_summary else "No timeline events."
    elif topic == "recalled_memory":
        if incident.memory.results:
            lessons = [r.get("lesson", "") for r in incident.memory.results if r.get("lesson")]
            if lessons:
                return f"Recalled lessons: {'; '.join(lessons[:2])}"
        return "No recalled memory available for this incident."
    else:
        return f"Incident {incident.id}: {incident.summary}. Status: {incident.status}. Risk: {incident.risk}. Next: {incident.next_check}"


@assistant_bp.post("/api/assistant/chat")
def chat():
    """Read-only Ultron conversation endpoint."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Provide a JSON object with message, incident_id, and topic fields.")

    message = data.get("message")
    incident_id = data.get("incident_id")
    topic = data.get("topic")

    # Validate message
    if not isinstance(message, str) or not message.strip():
        raise BadRequest("message is required and must be a non-empty string")
    if len(message) > 500:
        raise BadRequest("message must be 500 characters or fewer")

    # Validate incident_id if provided
    if incident_id is not None and not isinstance(incident_id, str):
        raise BadRequest("incident_id must be a string or null")

    # Validate topic if provided
    if topic is not None and not isinstance(topic, str):
        raise BadRequest("topic must be a string or null")

    # Resolve incident if provided
    incident = None
    if incident_id:
        incident = get_incident(incident_id)
        if not incident:
            raise BadRequest(f"Incident '{incident_id}' not found")

    # Detect topic
    detected_topic = detect_topic(message, topic)

    # Generate reply
    if incident:
        reply = format_incident_reply(incident, detected_topic)
    else:
        # Use latest alert
        alert = get_latest_alert()
        phrase = message.strip().lower().rstrip("?.! ")
        contextual_guardian = (
            alert and alert.get("origin") == "guardian-drill" and phrase in CONTEXTUAL_MEMORY_QUESTIONS
        )
        scope = None
        if detected_topic == "recalled_memory":
            if re.search(r"\b(?:shield|blocked requests?|intake rejections?)\b", phrase):
                scope = SHIELD_MEMORY_SCOPE
            elif re.search(r"\bguardian\b", phrase) or contextual_guardian:
                scope = MEMORY_SCOPE
        store = current_app.extensions.get("guardian_errors")
        latest_error = store.latest() if store and (
            (alert and alert.get("service") == "Guardian Android") or
            ("guardian" in phrase and "drill" not in phrase and "error" in phrase)
        ) else None
        if latest_error and detected_topic in ("recalled_memory", "next_check"):
            prior = latest_error["previous"]
            history = (f"Previous {latest_error['source']} observation: {prior}" if prior else
                       f"No previous match available. Memory status: {latest_error['state']}.")
            reply = f"{latest_error['operation']}. {history} Suggested check: {latest_error['check']}"
        elif scope:
            _, _, memories, status = current_app.extensions["nms_memory"].recall(*scope, limit=1)
            reply = f"{status} {memories[0].lesson}" if memories else status
        elif alert:
            reply = format_alert_reply(alert, detected_topic)
        else:
            reply = "No active alerts or incidents. Start a scenario replay to begin."

    result = {"reply": reply, "topic": detected_topic, "source": "rules"}
    if data.get("engine") == "openjarvis":
        context = {"evidence": reply[:1200]}
        if incident:
            scope = "replay:" + incident.id
            context.update(replay=incident.title, state=incident.state.to_dict(),
                           risk=incident.risk, timeline=[e.title for e in incident.timeline[-5:]],
                           lessons=[r.get("lesson", "")[:450] for r in incident.memory.results[:2]])
        else:
            scope = "live:" + str((alert or {}).get("occurred_at", "none"))
            if latest_error:
                context["guardian_diagnostic"] = latest_error
            recovery = current_app.extensions.get("recovery")
            if recovery:
                context["notes_recovery"] = {k: v for k, v in recovery.status.items()
                                             if k in ("state", "pattern", "detail", "route", "saved")}
            if alert:
                context["latest"] = {k: alert.get(k) for k in (
                    "title", "service", "location", "cause", "occurred_at", "evidence")}
        try:
            answer = Jarvis.configured().chat(message, scope_for(scope), context)
            result.update(reply=answer, source="openjarvis")
        except Unavailable as error:
            result["notice"] = str(error)
    return jsonify(result)
