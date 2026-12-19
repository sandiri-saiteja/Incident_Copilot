"""Loopback notes service and its trusted local recovery adapter."""
import argparse
from contextlib import closing, contextmanager
from hashlib import sha256
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from threading import Thread
import time

from flask import Flask, request
import requests
from werkzeug.serving import make_server

from .recovery import Repair


@contextmanager
def database(path):
    with closing(sqlite3.connect(path)) as db, db:
        yield db


def initialize(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with database(path) as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, digest TEXT UNIQUE,
                compromised INTEGER DEFAULT 0, revoked INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS notes (body TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, page_size INTEGER);
            INSERT OR IGNORE INTO settings VALUES (1, 20);
        """)


def issue(path):
    token = secrets.token_urlsafe(32)
    with database(path) as db:
        sid = db.execute("INSERT INTO sessions(digest) VALUES (?)",
                         (sha256(token.encode()).hexdigest(),)).lastrowid
    return sid, token


def notes_app(path):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 8192

    @app.get("/health")
    def health():
        with database(path) as db:
            size = db.execute("SELECT page_size FROM settings WHERE id=1").fetchone()[0]
            db.execute("SELECT body FROM notes LIMIT 1").fetchone()
        return {"pid": os.getpid()}, 200 if 1 <= size <= 100 else 503

    @app.route("/notes", methods=["GET", "POST"])
    def notes():
        auth = request.authorization
        if not auth or auth.type.lower() != "bearer" or not auth.token:
            return "", 401
        digest = sha256(auth.token.encode()).hexdigest()
        with database(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sessions WHERE digest=? AND compromised=0 AND revoked=0",
                              (digest,)).fetchone():
                return "", 401
            size = db.execute("SELECT page_size FROM settings WHERE id=1").fetchone()[0]
            if not 1 <= size <= 100:
                return "", 503
            if request.method == "POST":
                body = request.get_json()
                if not isinstance(body, dict) or not isinstance(body.get("text"), str):
                    return "", 400
                db.execute("INSERT INTO notes VALUES (?)", (body["text"],))
                return "", 201
            return {"notes": [r[0] for r in db.execute(
                "SELECT body FROM notes ORDER BY rowid DESC LIMIT ?", (size,))]}

    return app


class NotesAdapter:
    def __init__(self, path, port):
        self.path, self.port = path, port
        initialize(path)
        self.child = None

    def down(self):
        return self.child is None or self.child.poll() is not None

    def healthy(self, *, startup=False):
        if self.down():
            return False
        try:
            with requests.Session() as session:
                session.trust_env = False
                r = session.get(f"http://127.0.0.1:{self.port}/health",
                                timeout=1, allow_redirects=False)
                return (r.status_code == 200 or (startup and r.status_code == 503)) and (
                    r.json().get("pid") == self.child.pid)
        except (requests.RequestException, ValueError, AttributeError):
            return False

    def start(self):
        if not self.down():
            return
        self.child = subprocess.Popen(
            [sys.executable, "-m", "backend.notes", "serve", "--db", str(self.path),
             "--port", str(self.port)], stdin=subprocess.PIPE,
            cwd=Path(__file__).resolve().parents[1],
            env={k: v for k, v in os.environ.items() if k.upper() in
                 {"PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LANG", "HOME"}})
        for _ in range(50):
            if self.healthy(startup=True) or self.down():
                break
            time.sleep(.1)

    def close(self):
        if self.child:
            self.child.stdin.close()
            try:
                self.child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.child.terminate()
                self.child.wait(timeout=3)

    def query(self, sql, params=()):
        with database(self.path) as db:
            return db.execute(sql, params).fetchall()

    def session_repair(self, sid):
        def state():
            return self.query("SELECT compromised,revoked FROM sessions WHERE id=?", (sid,))

        return Repair(
            "confirmed-session-v1", str(sid),
            "Revoke the confirmed session, erase its token digest and verify revocation.",
            lambda: state() == [(1, 0)],
            lambda: state() == [(1, 0)] and self.integrity(),
            lambda: self.query("UPDATE sessions SET revoked=1,digest=NULL WHERE id=? AND compromised=1", (sid,)),
            lambda: self.query("SELECT revoked,digest FROM sessions WHERE id=?", (sid,)) == [(1, None)],
        )

    def integrity(self):
        return self.query("PRAGMA quick_check") == [("ok",)]

    def repairs(self, pending=()):
        ids = {row[0] for row in self.query("SELECT id FROM sessions WHERE compromised=1 AND revoked=0")}
        ids.update(int(j["target"]) for j in pending if j["pattern"] == "confirmed-session-v1")
        for sid in sorted(ids):
            yield self.session_repair(sid)

        def invalid():
            return bool(self.query("SELECT 1 FROM settings WHERE id=1 AND page_size NOT BETWEEN 1 AND 100"))

        yield Repair("invalid-page-size-v1", "settings",
                     "Restore the invalid page size to 20 and verify the database and HTTP health.",
                     invalid, lambda: invalid() and self.integrity(),
                     lambda: self.query("UPDATE settings SET page_size=20 WHERE id=1 AND page_size NOT BETWEEN 1 AND 100"),
                     lambda: not invalid() and self.healthy())
        yield Repair("exited-worker-v1", "worker",
                     "Restart the exited notes process and verify its PID and HTTP health.",
                     self.down, lambda: self.down() and self.integrity(), self.start, self.healthy)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["serve", "issue", "compromise", "bad-setting"])
    parser.add_argument("--db", type=Path, default=Path("data/notes.sqlite"))
    parser.add_argument("--port", type=int, default=8091)
    parser.add_argument("--session", type=int)
    args = parser.parse_args()
    initialize(args.db)
    if args.operation == "serve":
        server = make_server("127.0.0.1", args.port, notes_app(args.db))
        def stop_on_eof():
            sys.stdin.buffer.read()
            server.shutdown()
        Thread(target=stop_on_eof, daemon=True).start()
        server.serve_forever()
    elif args.operation == "issue":
        sid, token = issue(args.db)
        print(f"Session {sid}. Private bearer token: {token}")
    elif args.operation == "compromise":
        with database(args.db) as db:
            if not db.execute("UPDATE sessions SET compromised=1 WHERE id=? AND revoked=0",
                              (args.session,)).rowcount:
                parser.error("Supply an active --session ID")
    else:
        with database(args.db) as db:
            db.execute("UPDATE settings SET page_size=0 WHERE id=1")
