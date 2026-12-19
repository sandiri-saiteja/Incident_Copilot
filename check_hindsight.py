"""Check that a synthetic incident can be stored and recalled from Hindsight Cloud."""

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import os
import sys

from dotenv import load_dotenv
from requests import RequestException

from backend.memory import HindsightAdapter, MemoryRecord


def main() -> int:
    load_dotenv(Path(__file__).with_name(".env"))
    if not os.environ.get("HINDSIGHT_API_KEY", "").strip():
        print("Hindsight Cloud is not configured. Set HINDSIGHT_API_KEY in the project .env.", file=sys.stderr)
        return 2

    marker = f"setup-{uuid4().hex[:12]}"
    record = MemoryRecord(
        id=marker,
        service="incident-copilot-setup",
        environment="demo",
        pattern=marker,
        incident_id=marker,
        summary=f"Synthetic Cloud setup check {marker}. A simulated checkout restored its known-good configuration.",
        lesson="Record the starting and restored versions in the recovery timeline.",
        evidence=[],
        checks_performed=["Synthetic configuration restore"],
        outcome="setup verification",
        created_at=datetime.now(timezone.utc).isoformat(),
        config_at_time="demo-v2",
        known_good_config="demo-v1",
    )
    cloud = HindsightAdapter()
    if not cloud.save(record):
        print("Cloud did not confirm the save. Check the bank ID, API endpoint, and key access.", file=sys.stderr)
        return 1

    try:
        recalled = cloud.recall(record.service, record.environment, marker, limit=3)
    except (RequestException, ValueError):
        print("Cloud acknowledged the save, but the recall request failed.", file=sys.stderr)
        return 1
    if not recalled:
        print("Cloud acknowledged the save, but returned no match for this check.", file=sys.stderr)
        return 1

    print("Hindsight Cloud verified: saved and recalled one synthetic setup record.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
