"""Core data models for Incident Copilot."""

from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Optional, List, Dict, Any
import uuid


@dataclass
class TimelineEvent:
    """A single event in the incident timeline."""
    time: str
    title: str
    detail: str
    kind: str  # signal, security, action, memory, recovery
    source: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class IncidentState:
    """Runtime state of the simulated incident."""
    session: str = "active"  # active, revoked
    config: str = ""
    known_good_config: str = ""
    can_restore: bool = True
    confirmed: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MemoryInfo:
    """Memory backend status and results."""
    backend: str = "local"  # local, hindsight
    status: str = "ready"  # ready, unavailable, empty, recalled
    results: List[Dict[str, Any]] = field(default_factory=list)
    message: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class BriefResponse:
    """Response from a brief request."""
    text: str
    source: str  # rules, groq

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Scenario:
    """Scenario fixture definition."""
    id: str
    title: str
    summary: str
    service: str
    environment: str
    pattern: str
    risk: str  # routine, review, required
    events: List[TimelineEvent]
    signals: Dict[str, Any]
    active_config: str
    known_good_config: str
    next_check: str
    challenge: str
    outcome: Dict[str, Any]

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Scenario":
        events = [TimelineEvent(**e) for e in data.get("events", [])]
        return cls(
            id=data["id"],
            title=data["title"],
            summary=data["summary"],
            service=data["service"],
            environment=data["environment"],
            pattern=data["pattern"],
            risk=data["risk"],
            events=events,
            signals=data["signals"],
            active_config=data["active_config"],
            known_good_config=data["known_good_config"],
            next_check=data["next_check"],
            challenge=data["challenge"],
            outcome=data["outcome"],
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "service": self.service,
            "environment": self.environment,
            "pattern": self.pattern,
            "risk": self.risk,
            "events": [e.to_dict() for e in self.events],
            "signals": self.signals,
            "active_config": self.active_config,
            "known_good_config": self.known_good_config,
            "next_check": self.next_check,
            "challenge": self.challenge,
            "outcome": self.outcome,
        }


def next_replay_time(timeline: List[TimelineEvent]) -> str:
    """Advance the synthetic incident clock when a replay action is recorded."""
    if not timeline:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    previous = datetime.fromisoformat(timeline[-1].time.replace("Z", "+00:00"))
    return (previous + timedelta(seconds=1)).isoformat().replace("+00:00", "Z")

@dataclass
class Incident:
    """An active incident instance."""
    id: str
    scenario_id: str
    title: str
    summary: str
    status: str
    risk: str
    timeline: List[TimelineEvent]
    next_check: str
    challenge: str
    memory: MemoryInfo
    state: IncidentState
    created_at: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")

    @classmethod
    def create(cls, scenario: Scenario, memory: MemoryInfo) -> "Incident":
        """Create a new incident from a scenario fixture."""
        incident_id = str(uuid.uuid4())[:8]
        timeline = list(scenario.events)

        # Apply deterministic containment based on fixture signals
        state = IncidentState(
            session="active",
            config=scenario.active_config,
            known_good_config=scenario.known_good_config,
            can_restore=bool(scenario.signals.get("config_changed")) and scenario.active_config != scenario.known_good_config,
            confirmed=False,
        )

        # If confirmed compromise, auto-revoke session
        if scenario.signals.get("confirmed_compromise"):
            state.session = "revoked"
            timeline.append(TimelineEvent(
                time=next_replay_time(timeline),
                title="Session revoked (automatic containment)",
                detail="Confirmed compromise triggered automatic session revocation.",
                kind="action",
                source="Policy engine"
            ))

        return cls(
            id=incident_id,
            scenario_id=scenario.id,
            title=scenario.title,
            summary=scenario.summary,
            status="active",
            risk=scenario.risk,
            timeline=timeline,
            next_check=scenario.next_check,
            challenge=scenario.challenge,
            memory=memory,
            state=state,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "scenario_id": self.scenario_id,
            "title": self.title,
            "summary": self.summary,
            "status": self.status,
            "risk": self.risk,
            "timeline": [e.to_dict() for e in self.timeline],
            "next_check": self.next_check,
            "challenge": self.challenge,
            "memory": self.memory.to_dict(),
            "state": self.state.to_dict(),
        }

    def restore(self) -> None:
        """Restore to known-good configuration."""
        if self.state.can_restore:
            previous_config = self.state.config
            target_config = self.state.known_good_config
            self.state.config = target_config
            self.state.can_restore = False
            self.timeline.append(TimelineEvent(
                time=next_replay_time(self.timeline),
                title="Configuration restored to known-good version",
                detail=f"Restored checkout config from {previous_config} to {target_config}.",
                kind="recovery",
                source="Operator action"
            ))

    def confirm(self) -> None:
        """Mark incident outcome as confirmed and save to memory."""
        self.state.confirmed = True
        self.status = "confirmed"
        self.timeline.append(TimelineEvent(
            time=next_replay_time(self.timeline),
            title="Incident outcome confirmed",
            detail="Verified outcome recorded for future recall.",
            kind="memory",
            source="Operator confirmation"
        ))