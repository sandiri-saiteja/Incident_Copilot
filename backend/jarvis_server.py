"""Dedicated OpenJarvis HTTP process. Run with the installed OpenJarvis interpreter."""
import os
from pathlib import Path
import sys
from threading import Thread

import uvicorn
from fastapi.responses import JSONResponse
from openjarvis.engine.ollama import OllamaEngine
from openjarvis.server.app import create_app
from openjarvis.tools.storage.sqlite import SQLiteMemory


def main():
    model = os.environ["OPENJARVIS_MODEL"]
    key = os.environ["OPENJARVIS_API_KEY"]
    root = Path(os.environ["INCIDENT_DATA_DIR"])
    root.mkdir(parents=True, exist_ok=True)
    memory = SQLiteMemory(root / "jarvis-memory.sqlite")
    app = create_app(OllamaEngine(host="http://127.0.0.1:11434"), model,
                     engine_name="ollama", api_key=key, memory_backend=memory,
                     own_memory_backend=True, cors_origins=[])
    allowed = {"/health", "/v1/models", "/v1/info", "/v1/chat/completions",
               "/v1/memory/store", "/v1/memory/search"}

    @app.middleware("http")
    async def restrict(request, call_next):
        if request.url.path not in allowed:
            return JSONResponse({}, status_code=404)
        if request.url.path == "/v1/chat/completions":
            body = await request.json()
            if body.get("model") != model or body.get("tools") or body.get("stream"):
                return JSONResponse({}, status_code=400)
        return await call_next(request)

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1",
                            port=int(os.environ["OPENJARVIS_PORT"]), log_level="warning"))

    def watch_parent():
        sys.stdin.buffer.read()
        server.should_exit = True

    Thread(target=watch_parent, daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
