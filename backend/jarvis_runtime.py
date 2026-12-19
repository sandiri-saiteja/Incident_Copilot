"""Start a private Ollama-only OpenJarvis instance without changing the desktop server."""
import os
from pathlib import Path
import secrets
import subprocess


def launch():
    if os.getenv("OPENJARVIS_MODE", "private") != "private":
        return None
    installed = Path(os.environ.get("LOCALAPPDATA", "")) / "OpenJarvis/src/.venv/Scripts/python.exe"
    python = Path(os.getenv("OPENJARVIS_PYTHON") or installed)
    os.environ["OPENJARVIS_PORT"] = os.getenv("OPENJARVIS_PRIVATE_PORT", "8011")
    os.environ["OPENJARVIS_API_KEY"] = secrets.token_urlsafe(36)
    os.environ["OPENJARVIS_MODEL"] = os.getenv("OPENJARVIS_MODEL") or "qwen3.5:2b"
    if not python.is_file():
        os.environ.pop("OPENJARVIS_API_KEY", None)
        return None
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "LOCALAPPDATA", "APPDATA", "USERPROFILE", "PATH", "SYSTEMROOT", "TEMP", "TMP",
        "WINDIR", "LANG", "HOME", "OPENJARVIS_PORT", "OPENJARVIS_API_KEY", "OPENJARVIS_MODEL"}}
    env["INCIDENT_DATA_DIR"] = str(Path(os.getenv("INCIDENT_DATA_DIR") or "data").resolve())
    env["NO_PROXY"] = "127.0.0.1,localhost"
    return subprocess.Popen([str(python), "-I", str(Path(__file__).with_name("jarvis_server.py"))],
                            env=env, stdin=subprocess.PIPE)


def shutdown(child):
    if child:
        child.stdin.close()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait(timeout=5)

