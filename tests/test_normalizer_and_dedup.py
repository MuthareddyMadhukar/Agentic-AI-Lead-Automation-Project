"""Tests for multi-channel normalization, cross-channel deduplication, and webhook idempotency."""

from __future__ import annotations

from pathlib import Path

from prewise_agent.config import Settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.models import LeadSource
from prewise_agent.normalizer import canonicalize_phone, normalize_lead_payload
from prewise_agent.workflow import LeadWorkflow


def test_normalize_four_channels() -> None:
    ig_dm = normalize_lead_payload(
        {
            "channel": "instagram_dm",
            "event_id": "m1",
            "ig_user_id": "u1",
            "username": "@FounderTest",
            "message": "Need an AI chatbot, reach me at founder@test.example or 9845011223",
        }
    )
    assert ig_dm.source == LeadSource.INSTAGRAM_DM
    assert ig_dm.instagram_handle == "foundertest"
    assert ig_dm.email == "founder@test.example"
    assert ig_dm.phone == "+919845011223"

    ig_meta_envelope = normalize_lead_payload(
        {
            "entry": [
                {
                    "id": "page_1",
                    "messaging": [
                        {"sender": {"id": "ig_999"}, "message": {"mid": "mid_1", "text": "Need web app"}}
                    ],
                }
            ]
        }
    )
    assert ig_meta_envelope.source == LeadSource.INSTAGRAM_DM
    assert ig_meta_envelope.event_id == "mid_1"

    ig_form = normalize_lead_payload(
        {
            "channel": "instagram_lead_form",
            "leadgen_id": "lg_1",
            "field_data": [
                {"name": "full_name", "values": ["Asha"]},
                {"name": "email", "values": ["Asha@Corp.Example"]},
                {"name": "project_details", "values": ["Need CRM setup"]},
            ],
        }
    )
    assert ig_form.source == LeadSource.INSTAGRAM_LEAD_FORM
    assert ig_form.email == "asha@corp.example"

    web = normalize_lead_payload(
        {
            "channel": "website",
            "event_id": "w1",
            "name": "Dev",
            "email": "dev@corp.example",
            "phone": "09845011223",
            "message": "Need Shopify app",
        }
    )
    assert web.source == LeadSource.WEBSITE_FORM
    assert web.phone == "+919845011223"
    assert canonicalize_phone("+91 98450-11223") == "+919845011223"


def test_cross_channel_dedup_and_idempotency(tmp_path: Path) -> None:
    crm = SQLiteCRMRepository(str(tmp_path / "crm.db"))
    wf = LeadWorkflow(settings=Settings(crm_db_path=str(tmp_path / "crm.db")), crm=crm)

    ig_payload = {
        "channel": "instagram_dm",
        "event_id": "evt_ig_100",
        "ig_user_id": "ig_55",
        "username": "rohan_startup",
        "name": "Rohan",
        "message": "Founder at QuickShip. Need CRM automation urgently this week, budget ₹4 lakh. Email rohan@quickship.example",
    }
    out1 = wf.process_webhook(ig_payload)
    assert not out1.deduplicated
    assert not out1.idempotent_replay

    # Exact duplicate webhook replay -> idempotent no-op
    out_replay = wf.process_webhook(ig_payload)
    assert out_replay.idempotent_replay is True
    assert out_replay.lead_id == out1.lead_id
    assert len(crm.list_outbound_messages(out1.lead_id)) == 1

    # Different channel (Website) with same email -> merges into single lead
    web_payload = {
        "channel": "website",
        "event_id": "evt_web_101",
        "name": "Rohan",
        "email": "rohan@quickship.example",
        "phone": "+91 98100 98100",
        "message": "Following up from Instagram DM, please send Google Meet link.",
    }
    out2 = wf.process_webhook(web_payload, bypass_cooldown=True)
    assert out2.deduplicated is True
    assert out2.lead_id == out1.lead_id
    stored = crm.get_lead(out1.lead_id)
    assert stored is not None
    assert set(stored.sources_seen) == {LeadSource.INSTAGRAM_DM, LeadSource.WEBSITE_FORM}
    assert len(crm.list_leads()) == 1
