"""Integration tests for FastAPI webhook endpoints and Streamlit dashboard UI."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from prewise_agent import api
from prewise_agent.config import Settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.workflow import LeadWorkflow


def test_fastapi_webhooks_and_crm_api(tmp_path: Path, monkeypatch) -> None:
    db_path = str(tmp_path / "api_test.db")
    monkeypatch.setattr(
        api,
        "_get_workflow",
        lambda: LeadWorkflow(
            settings=Settings(crm_db_path=db_path),
            crm=SQLiteCRMRepository(db_path),
        ),
    )

    client = TestClient(api.app)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.post(
        "/webhooks/instagram",
        json={
            "event_id": "api_ig_1",
            "ig_user_id": "u_api_1",
            "name": "Meera",
            "message": "Founder at RetailX. Need Shopify + AI chatbot urgently next week, budget ₹4 lakh. Email: meera@retailx.example",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["score"] == "Hot"
    assert body["routing_action"] == "book_meeting"
    lead_id = body["lead_id"]

    # Illegal transition check (Follow-up Sent -> New is forbidden)
    bad_trans = client.post(
        f"/leads/{lead_id}/status",
        json={"target_status": "New"},
    )
    assert bad_trans.status_code == 409

    # Valid transition to Handed Over
    ok_trans = client.post(
        f"/leads/{lead_id}/status",
        json={"target_status": "Handed Over", "reason": "Escalated to senior AE"},
    )
    assert ok_trans.status_code == 200
    assert ok_trans.json()["status"] == "Handed Over"

    # Human feedback logging
    fb = client.post(
        f"/leads/{lead_id}/feedback",
        json={"actual_outcome": "qualified_hot", "human_notes": "Booked call"},
    )
    assert fb.status_code == 200

    audits = client.get("/audit-logs")
    assert audits.status_code == 200
    assert len(audits.json()) >= 1


def test_streamlit_dashboard_renders_and_simulates(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CRM_DB_PATH", str(tmp_path / "ui_test.db"))
    app_path = Path(__file__).resolve().parent.parent / "app" / "dashboard.py"
    at = AppTest.from_file(app_path, default_timeout=45).run(timeout=45)
    assert not at.exception

    # Run the default Hot scenario in the Live simulator tab
    at.button(key="run_sim_btn").click().run(timeout=30)
    assert not at.exception
    assert at.session_state["last_outcome"]["score"] == "Hot"
    assert at.session_state["last_outcome"]["routing_action"] == "book_meeting"
