"""Code-enforced Finite State Machine for lead lifecycle transitions."""

from __future__ import annotations

from prewise_agent.models import ActivityEvent, LeadStatus


class InvalidStateTransitionError(ValueError):
    """Raised when an illegal lead status transition is attempted."""


# Valid status transitions enforced strictly in Python code, never delegated to an LLM prompt.
VALID_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.SCORED: {
        LeadStatus.QUALIFYING,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.NURTURE,
        LeadStatus.PARKED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.FOLLOW_UP_SENT: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.NURTURE,
        LeadStatus.PARKED,
        LeadStatus.HANDED_OVER,
        LeadStatus.CLOSED,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.NURTURE: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        LeadStatus.HANDED_OVER,
        LeadStatus.CLOSED,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.PARKED: {
        LeadStatus.QUALIFYING,
        LeadStatus.HANDED_OVER,
        LeadStatus.CLOSED,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.QUALIFYING,
        LeadStatus.CLOSED,
        LeadStatus.OPTED_OUT,
    },
    LeadStatus.CLOSED: {
        LeadStatus.OPTED_OUT,
    },
    # Compliance rule: once Opted-out, automated follow-up/nurture states are unreachable.
    LeadStatus.OPTED_OUT: set(),
}


class LeadStateMachine:
    """Enforces valid lifecycle state transitions and emits activity logs."""

    @staticmethod
    def can_transition(current: LeadStatus, target: LeadStatus) -> bool:
        """Check whether transitioning from current to target status is permitted."""
        return target in VALID_TRANSITIONS.get(current, set())

    @classmethod
    def transition(
        cls,
        current: LeadStatus,
        target: LeadStatus,
        *,
        actor: str = "workflow",
        reason: str = "",
    ) -> tuple[LeadStatus, ActivityEvent]:
        """Validate and perform a state transition, returning the new status and activity event."""
        if not cls.can_transition(current, target):
            raise InvalidStateTransitionError(
                f"Illegal transition from '{current.value}' to '{target.value}'"
            )

        event = ActivityEvent(
            event_type="status_transition",
            actor=actor,
            summary=f"Status: {current.value} -> {target.value}",
            details={"from": current.value, "to": target.value, "reason": reason},
        )
        return target, event
