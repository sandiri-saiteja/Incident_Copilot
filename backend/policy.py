"""Deterministic defense and recovery policy engine for Incident Copilot."""

from dataclasses import dataclass
from typing import Dict, Any, List, Optional
from datetime import datetime


@dataclass
class PolicyDecision:
    """Result of a policy evaluation."""
    action: str  # "contain", "restore", "review", "monitor"
    reason: str
    evidence: List[str]
    can_restore: bool = False


class PolicyEngine:
    """
    Deterministic policy engine that evaluates fixture signals and
    produces containment/recovery decisions.

    Rules:
    - confirmed_compromise=true -> contain (revoke session), can_restore if config_changed
    - confirmed_compromise=false + approval_status=valid -> monitor (routine)
    - confirmed_compromise=false + approval_status=expired -> review (no containment)
    - confirmed_compromise=false + approval_status=missing -> review (no containment)
    """

    def evaluate(self, signals: Dict[str, Any], active_config: str, known_good_config: str) -> PolicyDecision:
        """Evaluate signals and return a policy decision."""
        confirmed_compromise = signals.get("confirmed_compromise", False)
        approval_status = signals.get("approval_status", "missing")
        config_changed = signals.get("config_changed", False)

        can_restore = config_changed and active_config != known_good_config

        if confirmed_compromise:
            return PolicyDecision(
                action="contain",
                reason="Confirmed compromise detected by exercise controller",
                evidence=["confirmed_compromise=true"],
                can_restore=can_restore
            )

        if approval_status == "valid":
            return PolicyDecision(
                action="monitor",
                reason="Access change matches valid approval",
                evidence=["approval_status=valid", "confirmed_compromise=false"],
                can_restore=False
            )

        if approval_status == "expired":
            return PolicyDecision(
                action="review",
                reason="Access change occurred after approval expiry",
                evidence=["approval_status=expired", "confirmed_compromise=false"],
                can_restore=False
            )

        # approval_status == "missing" or any other value
        return PolicyDecision(
            action="review",
            reason="Access change without valid approval",
            evidence=["approval_status=missing", "confirmed_compromise=false"],
            can_restore=False
        )

    def evaluate_restore_eligibility(self, signals: Dict[str, Any], config: str, known_good_config: str) -> bool:
        """Check if restore action is eligible for the current incident state."""
        config_changed = signals.get("config_changed", False)
        return config_changed and config != known_good_config

    def evaluate_confirm_eligibility(self, incident_status: str, state_confirmed: bool) -> bool:
        """Check if confirm action is eligible."""
        return incident_status == "active" and not state_confirmed

    def get_next_check(self, signals: Dict[str, Any], active_config: str, known_good_config: str) -> str:
        """Generate the next diagnostic check recommendation."""
        confirmed_compromise = signals.get("confirmed_compromise", False)
        approval_status = signals.get("approval_status", "missing")
        config_changed = signals.get("config_changed", False)

        if confirmed_compromise and config_changed:
            return f"Compare checkout error rates for versions {known_good_config} and {active_config} before choosing a recovery action."

        if confirmed_compromise:
            return "Verify session invalidation independently of service recovery."

        if approval_status == "expired":
            return "Ask the security analyst to verify the expired access approval and preserve the audit record for review."

        if approval_status == "missing":
            return "Check for a current approval or independent confirmation of compromise before containment."

        # valid approval
        return "Document the matching approval and continue normal checkout monitoring."

    def get_challenge(self, signals: Dict[str, Any], active_config: str, known_good_config: str) -> str:
        """Generate a challenge to the current diagnosis."""
        confirmed_compromise = signals.get("confirmed_compromise", False)
        approval_status = signals.get("approval_status", "missing")
        config_changed = signals.get("config_changed", False)

        if confirmed_compromise and config_changed:
            return "The rollout and access alert overlap in time. Compare version-level errors and review the approval record before linking them."

        if confirmed_compromise:
            return "A successful checkout probe supports service recovery. Review the separate session evidence before closing the security track."

        if approval_status == "expired":
            return "An expired approval supports review. Check for a current approval or independent confirmation of compromise before containment."

        if approval_status == "missing":
            return "An earlier valid approval does not apply after its recorded expiry. Keep the access review and service diagnosis separate."

        # valid approval
        return "Verify the approval scope and time window directly if the access event changes."

    def get_handoff(self, signals: Dict[str, Any], timeline: List[Dict[str, Any]], state: Dict[str, Any]) -> str:
        """Generate a handoff brief for the next engineer."""
        confirmed_compromise = signals.get("confirmed_compromise", False)
        approval_status = signals.get("approval_status", "missing")
        config_changed = signals.get("config_changed", False)

        lines = [
            "INCIDENT HANDOFF BRIEF",
            "=" * 40,
            "",
            f"Risk: {'REQUIRED' if confirmed_compromise else approval_status.upper()}",
            f"Service: checkout",
            f"Environment: demo",
            "",
            "TIMELINE:",
        ]

        for event in timeline:
            lines.append(f"  {event.get('time', '')} - {event.get('title', '')}")
            lines.append(f"    {event.get('detail', '')}")
            lines.append("")

        lines.extend([
            "CURRENT STATE:",
            f"  Session: {state.get('session', 'active')}",
            f"  Config: {state.get('config', 'unknown')}",
            f"  Known-good config: {state.get('known_good_config', 'unknown')}",
            f"  Can restore: {state.get('can_restore', False)}",
            f"  Confirmed: {state.get('confirmed', False)}",
            "",
            "RECOMMENDED ACTIONS:",
        ])

        if confirmed_compromise:
            if state.get("session") == "active":
                lines.append("  1. Revoke compromised session (automatic containment)")
            if state.get("can_restore") and not state.get("confirmed"):
                lines.append("  2. Restore known-good configuration")
            lines.append("  3. Verify both session revocation and config restoration independently")
            lines.append("  4. Confirm outcome for future recall")
        elif approval_status == "expired":
            lines.append("  1. Security analyst to review expired approval")
            lines.append("  2. Preserve audit record (IAM-403)")
            lines.append("  3. Keep service diagnosis separate from access review")
        elif approval_status == "missing":
            lines.append("  1. Check for current approval or independent compromise confirmation")
            lines.append("  2. Route for manual security review")
        else:
            lines.append("  1. Document approval match")
            lines.append("  2. Continue normal monitoring")

        return "\n".join(lines)