"""Single-writer recovery loop. Only local adapter code can perform repairs."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
import time
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .memory import MemoryRecord


@dataclass(frozen=True)
class Repair:
    pattern: str
    target: str  # Opaque local resource ID, never sent to memory
    label: str
    needed: Callable[[], bool]
    diagnose: Callable[[], bool]
    apply: Callable[[], None]
    verified: Callable[[], bool]


class Recovery:
    def __init__(self, root, service, environment, memory, publish):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.service, self.environment = service, environment
        self.memory, self.publish = memory, publish
        self.status = {"state": "watching"}
        self.next_sync = 0

    def sync_one(self):
        """Retry a failed Hindsight write independently of the repair itself."""
        if self.memory.primary_backend != "hindsight" or time.monotonic() < self.next_sync:
            return
        path = next(self.root.glob("*.retry"), None)
        if not path:
            return
        self.next_sync = time.monotonic() + 60
        record = MemoryRecord(**json.loads(path.read_text()))
        if self.memory.hindsight.save(record):
            path.unlink()
            if self.status.get("id") == record.incident_id:
                self.status = {**self.status, "saved": {"local": True, "hindsight": True},
                               "detail": "Verified recovery synced to Hindsight."}

    def run(self, repair):
        scope = (self.service, self.environment, repair.pattern)
        key = sha256(json.dumps((*scope, repair.target)).encode()).hexdigest()
        path = self.root / (key + ".json")
        job = json.loads(path.read_text()) if path.exists() else None
        if not job and not repair.needed():
            return
        if job and job["phase"] == "review":
            if repair.verified():
                path.unlink()
            else:
                self.status = {"state": "review", **job}
            return

        def checkpoint(phase):
            job["phase"] = phase
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(job))
            temp.replace(path)
            self.status = {"state": phase, **job}

        def notify(title, detail):
            self.status = {**job, "state": job["phase"], "detail": detail}
            self.publish(title, repair.pattern, detail)

        if not job:
            job = dict(id=uuid4().hex, pattern=repair.pattern, target=repair.target,
                       attempts=0, route="diagnosis")
            checkpoint("detected")
            notify("Incident detected", repair.label)
        if job["phase"] == "detected":
            backend, status, records, _ = self.memory.recall(*scope)
            if not records and backend == "hindsight" and any(self.root.glob("*.retry")):
                pending_ids = {p.stem for p in self.root.glob("*.retry")}
                records = [r for r in self.memory.local.recall(*scope) if r.id in pending_ids]
                if records:
                    backend, status = "local", "pending_sync"
            # A recalled fact may be paraphrased. Require a matching verified receipt.
            trusted = {r.id for r in self.memory.local.recall(*scope, limit=100)
                       if r.outcome == "verified_app_recovery"}
            known = any(r.id in trusted or any(e in trusted for e in r.evidence)
                        for r in records)
            job.update(recall=backend, recall_status=status)
            if known:
                job["route"] = "reuse"
            elif not repair.diagnose():
                checkpoint("review")
                notify("Manual review required", "Diagnosis could not confirm the repair.")
                return
            checkpoint("ready")
            notify("Recovery plan selected", f"{job['route']} via {backend}. {repair.label}")

        # An interruption after apply may leave the action complete. Probe first.
        if job["phase"] in ("ready", "applying"):
            if not repair.verified():
                if job["attempts"] and not repair.needed() and job.get("probes", 0) < 3:
                    job["probes"] = job.get("probes", 0) + 1
                    checkpoint("applying")
                    return
                if job["attempts"] >= 3 or not repair.needed():
                    checkpoint("review")
                    notify("Manual review required", "Recovery could not be verified safely.")
                    return
                job["attempts"] += 1
                checkpoint("applying")
                repair.apply()
                if not repair.verified():
                    notify("Verification pending", repair.label)
                    return
            if not job["attempts"]:
                path.unlink()
                self.status = {"state": "cleared"}
                return
            job["verified_at"] = datetime.now(timezone.utc).isoformat()
            checkpoint("saving")

        record = MemoryRecord(
            id="mem-" + job["id"], incident_id=job["id"], service=self.service,
            environment=self.environment, pattern=repair.pattern,
            summary="Application recovery passed its independent check.",
            lesson=repair.label, evidence=[job["id"]], checks_performed=[repair.pattern],
            outcome="verified_app_recovery", created_at=job["verified_at"],
            config_at_time="", known_good_config="",
        )
        saved = self.memory.save(record)
        if not any(saved.values()):
            notify("Recovery storage pending", "Verification passed. Retrying storage only.")
            return
        if self.memory.primary_backend == "hindsight" and not saved["hindsight"]:
            retry = self.root / (record.id + ".retry")
            temp = retry.with_suffix(".tmp")
            temp.write_text(json.dumps(record.to_dict()))
            temp.replace(retry)
            self.next_sync = time.monotonic() + 60
        job["phase"] = "verified"
        job["saved"] = saved
        store = "Hindsight" if saved["hindsight"] else "local memory only"
        notify("Recovery verified", f"{repair.label} Saved to {store}.")
        path.unlink()

    def pending(self):
        return [json.loads(path.read_text()) for path in self.root.glob("*.json")]

    def poll(self, repairs):
        for repair in repairs:
            try:
                self.run(repair)
            except Exception:
                logging.exception("Recovery interrupted for %s", repair.pattern)
                self.status = {"state": "interrupted", "pattern": repair.pattern}
