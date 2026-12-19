"""Flask boundary for local reasoning and status."""
import secrets

from flask import Blueprint, request, session
from werkzeug.exceptions import BadRequest, Conflict

from .intelligence import Jarvis, Unavailable, PROMPT

openjarvis = Blueprint("openjarvis", __name__)


def scope_for(context):
    if "chat" not in session:
        session["chat"] = secrets.token_urlsafe(24)
    return session["chat"], context


@openjarvis.get("/api/assistant/status")
def status():
    client = Jarvis.configured()
    scope_for("welcome")
    try:
        client.check(full=True)
        return {"online": True, "model": client.model, "tools": False}
    except Unavailable as error:
        return {"online": False, "error": str(error), "tools": False}


@openjarvis.post("/api/assistant/reset")
def reset():
    if not request.is_json:
        raise BadRequest()
    session["chat"] = secrets.token_urlsafe(24)
    return {"reset": True}


def chat_messages(data):
    if not isinstance(data, dict):
        raise BadRequest("Send a JSON object with a message.")
    question = data.get("message")
    if not isinstance(question, str) or not question.strip() or len(question) > 500:
        raise BadRequest("Enter a question of up to 500 characters.")
    history = data.get("history", [])
    if not isinstance(history, list) or len(history) not in (0, 2):
        raise BadRequest("Send at most one completed conversation turn.")

    messages = [{"role": "system", "content": PROMPT}]
    for role, item in zip(("user", "assistant"), history):
        if not isinstance(item, dict) or item.get("role") != role:
            raise BadRequest("The previous turn must contain a question and reply.")
        content = item.get("content")
        if not isinstance(content, str) or not content.strip() or len(content) > 500:
            raise BadRequest("Each previous message must contain up to 500 characters.")
        messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": question.strip()})
    return messages


@openjarvis.get("/api/assistant/local")
def local_chat_settings():
    return {"configured": bool(Jarvis.configured().model)}


@openjarvis.post("/api/assistant/local")
def local_chat():
    data = request.get_json()
    messages = chat_messages(data)
    orb = data.get("surface") == "orb"
    context = {}
    if orb and isinstance(data.get("localTime"), str):
        context["device_time"] = data["localTime"][:100]

    client = Jarvis.configured()
    if not client.model:
        raise Conflict("Local OpenJarvis needs a model.")
    try:
        reply = client.chat(messages[-1]["content"], scope_for("orb" if orb else "general"),
                            context, messages[1:-1])
        return {"reply": reply, "source": "openjarvis"}
    except Unavailable as error:
        return {"error": str(error)}, 424
