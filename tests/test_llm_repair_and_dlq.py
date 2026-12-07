"""Tests for schema-validated LLM extraction retry/repair loop and DLQ fallback."""

from __future__ import annotations

from pathlib import Path

from prewise_agent.config import Settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.llm.base import LLMResponse, StructuredExtractor
from prewise_agent.llm.prompts import PromptVersion
from prewise_agent.models import ExtractedQualification, LeadStatus, NormalizedLead, RoutingAction
from prewise_agent.normalizer import normalize_lead_payload
from prewise_agent.workflow import LeadWorkflow


class MalformedThenFixedProvider:
    name = "mock-repair"
    model_name = "mock-repair-model"

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                raw_text='```json\n{"need_clarity": "NOT_A_VALID_ENUM", "broken": }\n```',
                model_name=self.model_name,
            )
        valid = ExtractedQualification(
            need_summary="AI chatbot",
            need_clarity="clear",
            budget_tier="explicit_mid",
            budget_text="₹2 lakh",
            timeline_urgency="urgent",
            timeline_text="next week",
            decision_maker=True,
            evidence_spans={"need": "AI chatbot", "budget": "₹2 lakh", "timeline": "next week"},
            llm_confidence=0.85,
            llm_reason="Valid repaired JSON",
        )
        return LLMResponse(raw_text=valid.model_dump_json(), model_name=self.model_name)


class AlwaysBrokenProvider:
    name = "mock-broken"
    model_name = "mock-broken-model"

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        return LLMResponse(raw_text="NOT JSON AT ALL", model_name=self.model_name)


def test_malformed_json_triggers_repair_and_succeeds() -> None:
    provider = MalformedThenFixedProvider()
    extractor = StructuredExtractor(provider, max_retries=2)
    lead = normalize_lead_payload(
        {
            "channel": "website",
            "event_id": "rep_1",
            "email": "a@b.example",
            "message": "Need AI chatbot urgently next week, budget ₹2 lakh",
        }
    )
    extracted, meta = extractor.extract(lead)
    assert extracted.need_clarity == "clear"
    assert meta["repair_attempts"] == 1


def test_persistent_failure_queues_to_dlq_and_can_replay(tmp_path: Path) -> None:
    db_path = str(tmp_path / "dlq.db")
    crm = SQLiteCRMRepository(db_path)
    broken_wf = LeadWorkflow(
        settings=Settings(crm_db_path=db_path, max_llm_retries=1),
        crm=crm,
        provider=AlwaysBrokenProvider(),
    )
    payload = {
        "channel": "website",
        "event_id": "dlq_evt_1",
        "name": "Ravi",
        "email": "ravi@company.example",
        "message": "Founder here, need mobile app urgently next week, budget ₹5 lakh.",
    }
    outcome = broken_wf.process_webhook(payload)
    assert outcome.queued_to_dlq is True
    assert outcome.status == LeadStatus.HANDED_OVER
    assert outcome.routing_action == RoutingAction.HUMAN_HANDOVER
    assert len(crm.list_dlq(include_resolved=False)) == 1

    # Replay using healthy local provider
    healthy_wf = LeadWorkflow(settings=Settings(crm_db_path=db_path), crm=crm)
    replay_res = healthy_wf.replay_dlq()
    assert len(replay_res) == 1
    assert replay_res[0]["status"] == "resolved"
    assert len(crm.list_dlq(include_resolved=False)) == 0
