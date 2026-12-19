#!/usr/bin/env python3
"""
Incident Copilot - Local synthetic incident replay for checkout service protection.
Flask application serving the API and static frontend.
"""

import json
import os
import secrets
import atexit
from pathlib import Path
from threading import Lock, Thread, Event
from dotenv import load_dotenv
from flask import Flask, g, request, jsonify, send_from_directory
from werkzeug.exceptions import HTTPException, NotFound, BadRequest

# Import backend modules
from backend.models import Scenario, Incident, MemoryInfo
from backend.policy import PolicyEngine
from backend.memory import MemoryManager, MemoryRecord
from backend.live import guardian_drill, live, observe_error, shield, alerts, parse_report
from backend.recovery import Recovery
from backend.guardian_errors import GuardianErrors
from backend.notes import NotesAdapter
from backend.assistant import assistant_bp, set_incidents
from backend.openjarvis import openjarvis
from backend.intelligence import Jarvis, Unavailable
from backend import jarvis_runtime

# Configuration
SCENARIOS_PATH = Path(__file__).parent / "scenarios.json"
STATIC_DIR = Path(__file__).parent / "static"

load_dotenv(Path(__file__).with_name(".env"))

# Load scenarios at startup
def load_scenarios() -> dict:
    with open(SCENARIOS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


scenarios_data = load_scenarios()
scenarios = {s["id"]: Scenario.from_dict(s) for s in scenarios_data["scenarios"]}

# In-memory incident store (demo only)
incidents: dict[str, Incident] = {}
action_lock = Lock()

# Policy engine and memory manager
policy_engine = PolicyEngine()
memory_manager = MemoryManager(
    use_hindsight=bool(os.environ.get("HINDSIGHT_API_KEY", "").strip()),
    use_groq=os.getenv("BRIEF_PROVIDER") == "groq" and bool(os.getenv("GROQ_API_KEY")),
)

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")
app.config.update(SECRET_KEY=secrets.token_bytes(32), SESSION_COOKIE_NAME="incident_copilot",
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict")
app.config["MAX_CONTENT_LENGTH"] = 4096
app.extensions["nms_memory"] = memory_manager
app.extensions["guardian_errors"] = GuardianErrors(memory_manager)
guardian_drill.start_memory_worker(memory_manager)
shield.start_memory_worker(memory_manager)
app.register_blueprint(live)
app.register_blueprint(assistant_bp)
app.register_blueprint(openjarvis)

# Set incident registry for assistant
set_incidents(incidents, action_lock)


@app.errorhandler(HTTPException)
def json_error(error):
    g.http_error = error
    return jsonify({"error": error.description}), error.code


@app.after_request
def report_server_error(response):
    if 500 <= response.status_code < 600:
        observe_error(g.get("http_error"), request, response.status_code)
    return response


@app.route("/")
def index():
    """Serve the main HTML page."""
    return send_from_directory(str(STATIC_DIR), "index.html")


@app.route("/api/scenarios")
def get_scenarios():
    """Return the scenario catalogue with memory backend info."""
    return jsonify({
        "scenarios": [
            {
                "id": s.id,
                "title": s.title,
                "summary": s.summary,
            }
            for s in scenarios.values()
        ],
        "memory_backend": memory_manager.primary_backend,
    })


@app.route("/api/run", methods=["POST"])
def run_scenario():
    """Create a new incident from a scenario fixture."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Provide a JSON object")
    scenario_id = data.get("scenario_id")
    use_memory = data.get("use_memory", True)
    if not isinstance(scenario_id, str) or not isinstance(use_memory, bool):
        raise BadRequest("Provide a scenario ID and a boolean use_memory value")
    scenario = scenarios.get(scenario_id)
    if not scenario:
        raise NotFound("Unknown scenario")

    if use_memory:
        backend, status, records, message = memory_manager.recall(
            scenario.service, scenario.environment, scenario.pattern,
        )
    else:
        backend, status, records, message = (
            memory_manager.primary_backend, "disabled", [], "Recall disabled for this replay.",
        )
    memory_info = MemoryInfo(
        backend=backend, status=status, results=[record.to_dict() for record in records],
        message=message,
    )

    # Create incident
    incident = Incident.create(scenario, memory_info)
    incidents[incident.id] = incident

    return jsonify(incident.to_dict()), 201


@app.route("/api/incidents/<incident_id>")
def get_incident(incident_id):
    """Return an incident by ID."""
    incident = incidents.get(incident_id)
    if not incident:
        raise NotFound(f"Incident '{incident_id}' not found")
    return jsonify(incident.to_dict())


@app.route("/api/incidents/<incident_id>/restore", methods=["POST"])
def restore_incident(incident_id):
    """Restore the incident to known-good configuration."""
    incident = incidents.get(incident_id)
    if not incident:
        raise NotFound(f"Incident '{incident_id}' not found")

    scenario = scenarios.get(incident.scenario_id)
    if not scenario:
        raise NotFound(f"Scenario '{incident.scenario_id}' not found")

    with action_lock:
        # Check eligibility
        if not policy_engine.evaluate_restore_eligibility(
            scenario.signals,
            incident.state.config,
            incident.state.known_good_config,
        ):
            return jsonify({
                "error": "Restore not eligible for this incident",
                "incident": incident.to_dict(),
            }), 409

        # Perform restore
        incident.restore()
    return jsonify(incident.to_dict())


@app.route("/api/incidents/<incident_id>/confirm", methods=["POST"])
def confirm_incident(incident_id):
    """Confirm and save the incident outcome."""
    incident = incidents.get(incident_id)
    if not incident:
        raise NotFound(f"Incident '{incident_id}' not found")

    scenario = scenarios.get(incident.scenario_id)
    if not scenario:
        raise NotFound(f"Scenario '{incident.scenario_id}' not found")

    with action_lock:
        if incident.state.can_restore:
            return jsonify({"error": "Restore the demo configuration before confirming the outcome"}), 409
        if not policy_engine.evaluate_confirm_eligibility(incident.status, incident.state.confirmed):
            return jsonify({"error": "Confirm not eligible for this incident"}), 409
        record = MemoryRecord.from_incident(
            incident.id, scenario.to_dict(), incident.state.to_dict(),
            [event.to_dict() for event in incident.timeline],
        )
        saved = memory_manager.save(record)
        if not any(saved.values()):
            return jsonify({"error": "Outcome was not saved. You can retry confirmation."}), 503
        incident.confirm()
        if saved["hindsight"]:
            incident.memory.message = "Verified outcome saved to Hindsight."
        elif memory_manager.primary_backend == "hindsight":
            incident.memory.message = "Hindsight save failed. Verified outcome saved to the local demo store."
        else:
            incident.memory.message = "Verified outcome saved to the local demo store."

    return jsonify(incident.to_dict())


@app.route("/api/incidents/<incident_id>/brief", methods=["POST"])
def get_brief(incident_id):
    """Generate a diagnostic brief for the incident."""
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise BadRequest("Provide a JSON object")
    kind = data.get("kind", "next_check")

    if kind not in ("next_check", "challenge", "handoff"):
        raise BadRequest("kind must be one of: next_check, challenge, handoff")

    incident = incidents.get(incident_id)
    if not incident:
        raise NotFound(f"Incident '{incident_id}' not found")

    scenario = scenarios.get(incident.scenario_id)
    if not scenario:
        raise NotFound(f"Scenario '{incident.scenario_id}' not found")

    # Get policy-based content
    if kind == "next_check":
        policy_text = policy_engine.get_next_check(scenario.signals, scenario.active_config, scenario.known_good_config)
    elif kind == "challenge":
        policy_text = policy_engine.get_challenge(scenario.signals, scenario.active_config, scenario.known_good_config)
    else:  # handoff
        policy_text = policy_engine.get_handoff(scenario.signals, [e.to_dict() for e in incident.timeline], incident.state.to_dict())

    # Policy is authoritative even when a generated explanation is available.
    memory_results = [MemoryRecord(**r) for r in incident.memory.results]
    policy_context = {
        "next_check": policy_engine.get_next_check(scenario.signals, scenario.active_config, scenario.known_good_config),
        "challenge": policy_engine.get_challenge(scenario.signals, scenario.active_config, scenario.known_good_config),
        "handoff": policy_engine.get_handoff(scenario.signals, [e.to_dict() for e in incident.timeline], incident.state.to_dict()),
    }

    if memory_results:
        lesson = next((record.lesson for record in memory_results if record.lesson), "")
        if lesson:
            history = f"Prior lesson to verify against current evidence: {lesson}"
            if kind == "next_check":
                policy_text = f"{history}\n\nCurrent check: {policy_text}"
            else:
                policy_text = f"{policy_text}\n\n{history}"

    if os.getenv("BRIEF_PROVIDER") == "groq":
        text = memory_manager.generate_brief(kind, incident.to_dict(), memory_results, policy_context)
        if text:
            return jsonify(text=text, source="groq")
    elif data.get("explain") is True:
        try:
            explanation = Jarvis.configured().brief(kind, {
                "replay": incident.title, "state": incident.state.to_dict(),
                "risk": incident.risk, "policy": policy_text[:1800],
            })
            return jsonify(source="openjarvis", explanation=explanation,
                           text=f"{policy_text}\n\nLocal analysis: {explanation['summary']}\nSuggested check: {explanation['check']}")
        except Unavailable as error:
            return jsonify(text=policy_text, source="rules", notice=str(error))
    return jsonify(text=policy_text, source="rules")


# Health check endpoint
@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/api/recovery/status")
def recovery_status():
    engine = app.extensions.get("recovery")
    if not engine:
        return {"state": "disabled"}
    return {k: v for k, v in engine.status.items() if k != "target"}


def supervise_notes(stop):
    root = Path(os.environ.get("INCIDENT_DATA_DIR") or SCENARIOS_PATH.parent / "data")
    adapter = NotesAdapter(root / "notes.sqlite", int(os.getenv("NOTES_PORT", "8091")))

    def publish(title, pattern, detail):
        alerts.publish(parse_report(dict(
            title=title, service="notes", location=pattern, cause=detail,
            kind="security" if pattern == "confirmed-session-v1" else "error",
            evidence="Local recovery supervisor",
        )))

    engine = Recovery(root / "notes-recovery", "notes", "local", memory_manager, publish)
    app.extensions["recovery"] = engine
    try:
        if not any(j["pattern"] == "exited-worker-v1" for j in engine.pending()):
            adapter.start()
        while not stop.is_set():
            try:
                engine.poll(adapter.repairs(engine.pending()))
                engine.sync_one()
            except Exception:
                app.logger.exception("Notes monitor failed")
                engine.status = {"state": "monitor_error"}
            stop.wait(2)
    finally:
        adapter.close()


if __name__ == "__main__":
    def retry_guardian_memory():
        while True:
            app.extensions["guardian_errors"].start()
            Event().wait(60)

    Thread(target=retry_guardian_memory, daemon=True).start()
    try:
        atexit.register(jarvis_runtime.shutdown, jarvis_runtime.launch())
    except OSError:
        app.logger.warning("Private OpenJarvis could not start. Evidence mode remains available.")
    # Development server
    port = int(os.environ.get("PORT", 8080))
    debug = os.environ.get("DEBUG", "false").lower() == "true"
    print(f"Starting Incident Copilot on http://localhost:{port}")
    print(f"Static files served from: {STATIC_DIR}")
    print(f"Scenarios loaded: {list(scenarios.keys())}")
    if os.getenv("NOTES_RECOVERY") == "1":
        stop = Event()
        worker = Thread(target=supervise_notes, args=(stop,), daemon=True)
        worker.start()
        try:
            app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
        finally:
            stop.set()
            worker.join(timeout=5)
    else:
        app.run(host="127.0.0.1", port=port, debug=debug, use_reloader=False)
