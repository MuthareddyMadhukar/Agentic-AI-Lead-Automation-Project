"""Tests for code-enforced Finite State Machine transitions."""

from __future__ import annotations

import pytest

from prewise_agent.models import LeadStatus
from prewise_agent.state_machine import InvalidStateTransitionError, LeadStateMachine


def test_valid_lifecycle_transitions() -> None:
    s, _ = LeadStateMachine.transition(LeadStatus.NEW, LeadStatus.QUALIFYING)
    s, _ = LeadStateMachine.transition(s, LeadStatus.SCORED)
    s, _ = LeadStateMachine.transition(s, LeadStatus.FOLLOW_UP_SENT)
    s, _ = LeadStateMachine.transition(s, LeadStatus.CLOSED)
    assert s == LeadStatus.CLOSED


def test_illegal_transitions_raise() -> None:
    with pytest.raises(InvalidStateTransitionError):
        LeadStateMachine.transition(LeadStatus.NEW, LeadStatus.FOLLOW_UP_SENT)

    with pytest.raises(InvalidStateTransitionError):
        LeadStateMachine.transition(LeadStatus.OPTED_OUT, LeadStatus.FOLLOW_UP_SENT)

    with pytest.raises(InvalidStateTransitionError):
        LeadStateMachine.transition(LeadStatus.OPTED_OUT, LeadStatus.NURTURE)

    with pytest.raises(InvalidStateTransitionError):
        LeadStateMachine.transition(LeadStatus.CLOSED, LeadStatus.SCORED)
