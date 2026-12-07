"""Tests for hybrid scoring rubric, Hot-lead recall protection, rate limits, and opt-out block."""

from __future__ import annotations

from pathlib import Path

from prewise_agent.config import Settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.models import LeadScoreTier, LeadStatus, RoutingAction
from prewise_agent.workflow import LeadWorkflow


def test_hot_recall_protection_and_hard_commitment_gate(tmp_path: Path) -> None:
    db_path = str(tmp_path / "scoring.db")
    wf = LeadWorkflow(settings=Settings(crm_db_path=db_path), crm=SQLiteCRMRepository(db_path))

    # Urgent founder with moderate need, no budget/contact -> 66/100 (<68), protected as Hot via recall override
    urgent_no_budget = wf.process_webhook(
        {
            "channel": "instagram_dm",
            "event_id": "h_recall_1",
            "ig_user_id": "u_recall_1",
            "message": "Founder here. Need a website urgently this week.",
        }
    )
    assert urgent_no_budget.score == LeadScoreTier.HOT
    assert urgent_no_budget.routing_action == RoutingAction.BOOK_MEETING
    assert urgent_no_budget.scoring_breakdown is not None
    assert urgent_no_budget.scoring_breakdown.total_points == 66
    assert urgent_no_budget.scoring_breakdown.recall_override_applied is True

    # Founder with clear need and near-term "this month" but NO budget and NO urgency -> Warm
    non_urgent_no_budget = wf.process_webhook(
        {
            "channel": "website",
            "event_id": "w_gate_1",
            "email": "founder@agency.example",
            "message": "I run a real estate agency, thinking to build a crm automation this month maybe, not sure what budget yet.",
        }
    )
    assert non_urgent_no_budget.score == LeadScoreTier.WARM
    assert non_urgent_no_budget.routing_action == RoutingAction.SEND_FOLLOWUP


def test_rate_limit_and_opt_out_block(tmp_path: Path) -> None:
    db_path = str(tmp_path / "limits.db")
    settings = Settings(
        crm_db_path=db_path,
        max_automated_messages_per_lead=2,
        followup_cooldown_minutes=0,
    )
    crm = SQLiteCRMRepository(db_path)
    wf = LeadWorkflow(settings=settings, crm=crm)

    # Message 1 -> sent (count=1)
    out1 = wf.process_webhook(
        {
            "channel": "website",
            "event_id": "rl_1",
            "email": "lead@limit.example",
            "message": "Founder here, need AI chatbot next week, budget ₹5 lakh.",
        }
    )
    assert out1.outbound_message is not None

    # Message 2 -> sent (count=2)
    out2 = wf.process_webhook(
        {
            "channel": "website",
            "event_id": "rl_2",
            "email": "lead@limit.example",
            "message": "Founder here, can you resend AI chatbot meeting slots? Budget ₹5 lakh, urgent next week.",
        }
    )
    assert out2.outbound_message is not None

    # Message 3 -> hits max_automated_messages_per_lead=2 -> hands over instead of spamming
    out3 = wf.process_webhook(
        {
            "channel": "website",
            "event_id": "rl_3",
            "email": "lead@limit.example",
            "message": "Following up again, urgent next week, ₹5 lakh budget.",
        }
    )
    assert out3.outbound_message is None
    assert out3.routing_action == RoutingAction.HUMAN_HANDOVER

    # Opt-out locks lead permanently
    out4 = wf.process_webhook(
        {
            "channel": "website",
            "event_id": "rl_4",
            "email": "lead@limit.example",
            "message": "STOP messaging me and unsubscribe.",
        }
    )
    assert out4.status == LeadStatus.OPTED_OUT
    assert out4.routing_action == RoutingAction.BLOCK_OPTED_OUT
