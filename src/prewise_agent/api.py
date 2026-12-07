"""FastAPI webhook receiver and CRM/Ops API for Prewise Lead Automation."""

from __future__ import annotations

from typing import Any, Literal, Optional

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from prewise_agent.config import get_settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.llm.prompts import PromptVersion
from prewise_agent.models import FeedbackEvent, LeadStatus
from prewise_agent.state_machine import InvalidStateTransitionError, LeadStateMachine
from prewise_agent.workflow import LeadWorkflow

app = FastAPI(
    title="Prewise Agentic AI Lead Automation API",
    version="0.1.0",
    description="Captures Instagram & Website leads, qualifies via schema-validated LLM, scores, routes, and enforces CRM reliability.",
)


def _get_workflow() -> LeadWorkflow:
    settings = get_settings()
    crm = SQLiteCRMRepository(settings.crm_db_path)
    return LeadWorkflow(settings=settings, crm=crm)


class StatusUpdateRequest(BaseModel):
    target_status: LeadStatus
    actor: str = "human-reviewer"
    reason: str = "Manual CRM status update"


class FeedbackRequest(BaseModel):
    actual_outcome: Literal["qualified_hot", "warm_engaged", "disqualified_cold", "spam"]
    human_notes: str = ""
    reviewer: str = "sales-rep"


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check."""
    settings = get_settings()
    return {"status": "ok", "provider": settings.llm_provider, "prompt_version": settings.prompt_version}


@app.post("/webhooks/instagram")
def ingest_instagram_webhook(
    payload: dict[str, Any],
    prompt_version: Optional[PromptVersion] = Query(default=None),
) -> dict[str, Any]:
    """Ingest Instagram DM, comment, or Lead Ad webhook payload."""
    enriched = dict(payload)
    enriched.setdefault("channel", "instagram_dm")
    wf = _get_workflow()
    outcome = wf.process_webhook(enriched, prompt_version=prompt_version)
    return outcome.model_dump(mode="json")


@app.post("/webhooks/website")
def ingest_website_webhook(
    payload: dict[str, Any],
    prompt_version: Optional[PromptVersion] = Query(default=None),
) -> dict[str, Any]:
    """Ingest Website enquiry form webhook payload."""
    enriched = dict(payload)
    enriched.setdefault("channel", "website")
    wf = _get_workflow()
    outcome = wf.process_webhook(enriched, prompt_version=prompt_version)
    return outcome.model_dump(mode="json")


@app.get("/leads")
def list_leads(status: Optional[LeadStatus] = None, limit: int = 100) -> list[dict[str, Any]]:
    """List CRM leads with optional status filtering."""
    wf = _get_workflow()
    leads = wf.crm.list_leads(limit=limit)
    if status is not None:
        leads = [l for l in leads if l.status == status]
    return [l.model_dump(mode="json") for l in leads]


@app.get("/leads/{lead_id}")
def get_lead(lead_id: str) -> dict[str, Any]:
    """Fetch a single CRM lead including extracted fields and activity history."""
    wf = _get_workflow()
    lead = wf.crm.get_lead(lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found")
    return {
        "lead": lead.model_dump(mode="json"),
        "outbound_messages": wf.crm.list_outbound_messages(lead_id=lead_id),
    }


@app.post("/leads/{lead_id}/status")
def transition_lead_status(lead_id: str, body: StatusUpdateRequest) -> dict[str, Any]:
    """Transition lead status using code-enforced FSM rules."""
    wf = _get_workflow()
    lead = wf.crm.get_lead(lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found")
    try:
        new_status, evt = LeadStateMachine.transition(
            lead.status, body.target_status, actor=body.actor, reason=body.reason
        )
    except InvalidStateTransitionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    lead.status = new_status
    if new_status == LeadStatus.OPTED_OUT:
        lead.opted_out = True
    lead.activity_history.append(evt)
    wf.crm.upsert_lead(lead)
    return lead.model_dump(mode="json")


@app.post("/leads/{lead_id}/feedback")
def submit_lead_feedback(lead_id: str, body: FeedbackRequest) -> dict[str, Any]:
    """Record human sales outcome feedback to calibrate lead scoring."""
    wf = _get_workflow()
    lead = wf.crm.get_lead(lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail=f"Lead {lead_id} not found")
    fb = FeedbackEvent(
        lead_id=lead_id,
        predicted_tier=lead.score,
        actual_outcome=body.actual_outcome,
        human_notes=body.human_notes,
        reviewer=body.reviewer,
    )
    wf.crm.add_feedback(fb)
    return fb.model_dump(mode="json")


@app.get("/audit-logs")
def get_audit_logs(limit: int = 100) -> list[dict[str, Any]]:
    """Return PII-masked audit log entries."""
    wf = _get_workflow()
    return wf.crm.list_audit_logs(limit=limit)


@app.get("/dlq")
def get_dlq(include_resolved: bool = False) -> list[dict[str, Any]]:
    """Inspect Dead Letter Queue items."""
    wf = _get_workflow()
    return [item.model_dump(mode="json") for item in wf.crm.list_dlq(include_resolved=include_resolved)]


@app.post("/dlq/replay")
def replay_dlq() -> list[dict[str, Any]]:
    """Replay unresolved Dead Letter Queue items."""
    wf = _get_workflow()
    return wf.replay_dlq()
