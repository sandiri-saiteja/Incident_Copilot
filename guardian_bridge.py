"""Relay allowlisted Guardian diagnostics from an authorized Android device over USB."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

from dotenv import dotenv_values
import requests

from backend.guardian_errors import diagnostic
from backend.guardian_drill import HEARTBEAT, parse_guardian_signal


PACKAGE = "com.example.guardian.jarvislab"
SYNC_PACKAGE = "com.example.guardian.nmssync"
PREFIX = "GUARDIAN_JARVIS "
def guardian_event(line, source="lab"):
    if not line.startswith(PREFIX):
        return None
    try:
        data = json.loads(line[len(PREFIX):])
        if not isinstance(data, dict):
            return None
        timestamp = data.get("occurred_at")
        if not isinstance(timestamp, str):
            return None
        occurred_at = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if occurred_at.utcoffset() is None:
            return None
    except (TypeError, ValueError, OverflowError, RecursionError):
        return None

    if source == "sync":
        return diagnostic(data)

    if source != "lab" or data.keys() != {"event", "occurred_at"} or data["event"] != "protected_test_record_denied":
        return None

    return {
        "kind": "security",
        "service": "Guardian Android test build",
        "location": "Protected test record",
        "title": "Guardian denied visitor access",
        "cause": "The visitor test role cannot open a record reserved for reviewers.",
        "evidence": "Guardian blocked access at the test screen before opening the record.",
        "occurred_at": occurred_at.isoformat(),
    }


def guardian_signal(line):
    if not line.startswith(PREFIX):
        return None
    try:
        return parse_guardian_signal(json.loads(line[len(PREFIX):]))
    except (ValueError, RecursionError):
        return None


def run(args):
    source = getattr(args, "source", "lab")
    sync = source == "sync"
    package = SYNC_PACKAGE if sync else PACKAGE
    name = "Guardian Sync Diagnostics" if sync else "Guardian Security Check"
    settings = dotenv_values(getattr(args, "env_file", None) or Path(__file__).with_name(".env"))
    token = (os.environ.get("JARVIS_INGEST_TOKEN", settings.get("JARVIS_INGEST_TOKEN")) or "").strip()
    if not token:
        raise RuntimeError("Set the intake token in the laptop's Incident Copilot .env file.")

    device = ["-s", args.serial] if args.serial else ["-d"]
    adb = ["adb", *device]
    result = subprocess.run(
        [*adb, "shell", "pidof", package], capture_output=True, text=True, timeout=8,
    )
    pid = result.stdout.strip()
    if result.returncode or not pid.isascii() or not pid.isdigit():
        raise RuntimeError(f"Connect and authorize the Android device over USB, then open {name}.")

    base_url = f"http://127.0.0.1:{args.port}/api/live"
    with requests.Session() as session, subprocess.Popen(
        [*adb, "logcat", "-b", "main", "-v", "raw", "--pid", pid, "-T", "1", "-s", "flutter:I"],
        stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
    ) as logcat:
        session.trust_env = False
        session.headers["Authorization"] = f"Bearer {token}"
        action = "Use the sync setup check on Android." if sync else "Run the Visitor access check on Android."
        print(f"Watching {name}. {action}", flush=True)
        try:
            for line in logcat.stdout:
                line = line.rstrip("\r\n")
                event = guardian_event(line, source)
                signal = guardian_signal(line) if sync and event is None else None
                target = "guardian" if signal else "report"
                if sync and event:
                    # Only forward fields already validated by diagnostic().
                    target = "guardian-error"
                    event = json.loads(line[len(PREFIX):])
                event = signal or event
                if event is None:
                    continue
                try:
                    result = session.post(f"{base_url}/{target}", json=event, timeout=3, allow_redirects=False)
                except requests.RequestException:
                    print("Cannot reach Jarvis on this laptop. Check the monitor and retry the check.", file=sys.stderr)
                    continue
                if result.status_code != 202:
                    print(f"Jarvis returned HTTP {result.status_code}. Check the local intake settings.", file=sys.stderr)
                    continue
                if signal and signal["event"] == HEARTBEAT:
                    continue
                delivered = "incident sync diagnostic" if sync else "access denial"
                print(f"Guardian {delivered} delivered to Jarvis.", flush=True)
                if args.once:
                    return
            raise RuntimeError("The Android log stream closed. Reconnect the device and run the bridge again.")
        finally:
            if logcat.poll() is None:
                logcat.terminate()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", help="ADB serial for a specific device or emulator. Defaults to the USB phone.")
    parser.add_argument("--port", type=int, default=8081, help="Jarvis's local port.")
    parser.add_argument("--source", choices=("lab", "sync"), default="lab", help="Guardian Android debug build to watch.")
    parser.add_argument("--env-file", type=Path, help="Use the portal's local .env for the intake token.")
    parser.add_argument("--once", action="store_true", help="Exit after one event is delivered.")
    args = parser.parse_args()
    try:
        run(args)
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
