"""End-to-end Agentic Lead Workflow Orchestrator."""

from __future__ import annotations

import time
from typing import Any, Optional

from prewise_agent.config import Settings, get_settings
from prewise_agent.crm.repository import CRMStorageError, SQLiteCRMRepository
from prewise_agent.delivery import DeliveryBlockedError, DeliveryGateway, DeliveryTransientError
from prewise_agent.guardrails import (
    mask_email,
    mask_phone,
    mask_pii_in_text,
    run_preflight_guardrails,
    verify_and_ground_extraction,
)
from prewise_agent.llm.base import ExtractionPipelineError, LLMProvider, StructuredExtractor
from prewise_agent.llm.prompts import (
    PromptVersion,
    build_clarifying_message,
    build_meeting_booking_message,
    build_nurture_message,
    build_warm_followup_message,
)
from prewise_agent.llm.providers import resolve_provider
from prewise_agent.models import (
    ActivityEvent,
    AuditLogEntry,
    DeadLetterItem,
    LeadRecord,
    LeadScoreTier,
    LeadStatus,
    NormalizedLead,
    RoutingAction,
    WorkflowOutcome,
    utc_now,
)
from prewise_agent.normalizer import normalize_lead_payload
from prewise_agent.scoring import score_lead
from prewise_agent.state_machine import LeadStateMachine


class LeadWorkflow:
    """Orchestrates Capture -> Guardrails -> Dedup -> Qualify -> Score -> Act -> Audit."""

    def __init__(
        self,
        *,
        settings: Optional[Settings] = None,
        crm: Optional[SQLiteCRMRepository] = None,
        provider: Optional[LLMProvider] = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.crm = crm or SQLiteCRMRepository(self.settings.crm_db_path)
        self.provider = provider or resolve_provider(self.settings)
        self.extractor = StructuredExtractor(
            self.provider,
            max_retries=self.settings.max_llm_retries,
            timeout_seconds=self.settings.llm_timeout_seconds,
        )
        self.delivery = DeliveryGateway(self.crm, self.settings)

    def process_webhook(
        self,
        raw_payload: dict[str, Any],
        *,
        prompt_version: Optional[PromptVersion] = None,
        bypass_cooldown: bool = False,
    ) -> WorkflowOutcome:
        """Execute the full lead automation pipeline for an incoming webhook payload."""
        start = time.perf_counter()
        active_prompt: PromptVersion = prompt_version or self.settings.prompt_version

        # 1. Capture & Normalize
        normalized = normalize_lead_payload(raw_payload)

        # 2. Idempotency check (repeated webhooks must not mutate CRM or resend follow-ups)
        existing_outcome = self.crm.get_idempotent_outcome(normalized.idempotency_key)
        if existing_outcome is not None:
            return existing_outcome

        # 3. De-duplication across channels (Instagram <-> Website)
        existing_lead = self.crm.find_existing_lead(normalized)
        deduplicated = existing_lead is not None
        if existing_lead is not None:
            lead = existing_lead
            if normalized.source not in lead.sources_seen:
                lead.sources_seen.append(normalized.source)
            self._merge_contact_details(lead, normalized)
            lead.activity_history.append(
                ActivityEvent(
                    event_type="cross_channel_merge"
                    if normalized.source != lead.primary_source
                    else "repeat_interaction",
                    actor="dedup",
                    summary=f"Merged incoming {normalized.source.value} message into existing lead {lead.id}.",
                    details={"event_id": normalized.event_id, "source": normalized.source.value},
                )
            )
        else:
            lead = LeadRecord(
                primary_source=normalized.source,
                sources_seen=[normalized.source],
                contact_details={
                    "full_name": normalized.full_name,
                    "email": normalized.email,
                    "phone": normalized.phone,
                    "instagram_handle": normalized.instagram_handle,
                    "company": normalized.company,
                    "location": normalized.location,
                },
                status=LeadStatus.NEW,
                activity_history=[
                    ActivityEvent(
                        event_type="lead_captured",
                        actor="capture",
                        summary=f"Captured new lead from {normalized.source.value}.",
                        details={"event_id": normalized.event_id},
                    )
                ],
            )

        # 4. Pre-flight deterministic Guardrails (Opt-out, Sensitive, Prompt Injection)
        guardrails = run_preflight_guardrails(normalized.raw_message)

        # Immediate Opt-out lock
        if lead.opted_out or guardrails.opt_out_detected:
            if lead.status != LeadStatus.OPTED_OUT:
                lead.status, evt = LeadStateMachine.transition(
                    lead.status, LeadStatus.OPTED_OUT, actor="guardrail", reason="Opt-out detected"
                )
                lead.activity_history.append(evt)
            lead.opted_out = True
            lead.score = LeadScoreTier.COLD
            lead.confidence = 0.98
            lead.reason = "Lead opted out of automated communication."
            self.crm.upsert_lead(lead, normalized)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            outcome = WorkflowOutcome(
                lead_id=lead.id,
                event_id=normalized.event_id,
                deduplicated=deduplicated,
                status=lead.status,
                score=lead.score,
                confidence=lead.confidence,
                reason=lead.reason,
                routing_action=RoutingAction.BLOCK_OPTED_OUT,
                guardrails=guardrails,
                latency_ms=latency_ms,
                model_used=self.provider.model_name,
                prompt_version=active_prompt,
            )
            self._write_audit(normalized, lead, outcome, {}, 0, 0, 0.0, 0)
            self.crm.save_idempotent_outcome(normalized.idempotency_key, outcome)
            return outcome

        # Immediate Sensitive-case / Prompt-injection handover
        if guardrails.requires_immediate_handover:
            if lead.status != LeadStatus.HANDED_OVER:
                lead.status, evt = LeadStateMachine.transition(
                    lead.status,
                    LeadStatus.HANDED_OVER,
                    actor="guardrail",
                    reason=guardrails.safe_reason or "Immediate human handover required",
                )
                lead.activity_history.append(evt)
            lead.owner = "human-escalation-queue"
            lead.handover_reason = guardrails.safe_reason
            lead.score = LeadScoreTier.COLD
            lead.confidence = 0.25 if guardrails.prompt_injection_detected else 0.90
            lead.reason = guardrails.safe_reason
            self.crm.upsert_lead(lead, normalized)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            outcome = WorkflowOutcome(
                lead_id=lead.id,
                event_id=normalized.event_id,
                deduplicated=deduplicated,
                status=lead.status,
                score=lead.score,
                confidence=lead.confidence,
                reason=lead.reason,
                routing_action=RoutingAction.HUMAN_HANDOVER,
                guardrails=guardrails,
                latency_ms=latency_ms,
                model_used=self.provider.model_name,
                prompt_version=active_prompt,
            )
            self._write_audit(normalized, lead, outcome, {}, 0, 0, 0.0, 0)
            self.crm.save_idempotent_outcome(normalized.idempotency_key, outcome)
            return outcome

        # Transition to Qualifying
        if lead.status != LeadStatus.QUALIFYING:
            lead.status, evt = LeadStateMachine.transition(
                lead.status, LeadStatus.QUALIFYING, actor="workflow", reason="Starting qualification"
            )
            lead.activity_history.append(evt)

        # 5. Qualify via Schema-Validated LLM Extraction (with Retry + Repair)
        try:
            extracted, llm_meta = self.extractor.extract(normalized, prompt_version=active_prompt)
        except ExtractionPipelineError as exc:
            # Push to DLQ & safely hand over to human without dropping the lead
            self.crm.enqueue_dlq(
                DeadLetterItem(
                    event_id=normalized.event_id,
                    stage="qualify_extract",
                    error_message=str(exc),
                    payload=raw_payload,
                )
            )
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.HANDED_OVER,
                actor="error_handler",
                reason="Extraction failed after retries; queued to DLQ.",
            )
            lead.activity_history.append(evt)
            lead.owner = "human-review-queue"
            lead.handover_reason = f"LLM extraction failure: {exc}"
            self.crm.upsert_lead(lead, normalized)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return WorkflowOutcome(
                lead_id=lead.id,
                event_id=normalized.event_id,
                deduplicated=deduplicated,
                status=lead.status,
                routing_action=RoutingAction.HUMAN_HANDOVER,
                guardrails=guardrails,
                latency_ms=latency_ms,
                queued_to_dlq=True,
                error=str(exc),
                model_used=self.provider.model_name,
                prompt_version=active_prompt,
            )

        # Grounding verification (strips hallucinated spans & neutralizes injection drift)
        extracted, guardrails = verify_and_ground_extraction(
            normalized.raw_message, extracted, guardrails
        )
        lead.extracted_fields = extracted
        self._merge_extracted_contacts(lead, extracted)

        # 6. Score (Hybrid Rubric + Hot-Lead Recall Protection + Calibrated Confidence)
        scoring = score_lead(
            normalized,
            extracted,
            guardrails,
            self.settings,
            prompt_version=active_prompt,
        )
        lead.score = scoring.tier
        lead.confidence = scoring.confidence
        lead.reason = scoring.reason
        lead.status, evt = LeadStateMachine.transition(
            lead.status,
            LeadStatus.SCORED,
            actor="scoring_engine",
            reason=f"Scored {scoring.tier.value} ({scoring.confidence:.2f})",
        )
        lead.activity_history.append(evt)

        # 7. Route & Act
        routing_action, outbound_message = self._route_and_act(
            lead=lead,
            normalized=normalized,
            scoring_tier=scoring.tier,
            confidence=scoring.confidence,
            clarifying_questions=extracted.clarifying_questions,
            bypass_cooldown=bypass_cooldown,
            raw_payload=raw_payload,
        )

        # Persist final lead state (with DLQ safeguard on CRM write failure)
        try:
            self.crm.upsert_lead(lead, normalized)
        except CRMStorageError as exc:
            self.crm.enqueue_dlq(
                DeadLetterItem(
                    event_id=normalized.event_id,
                    stage="crm_upsert",
                    error_message=str(exc),
                    payload=raw_payload,
                )
            )
            raise

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        outcome = WorkflowOutcome(
            lead_id=lead.id,
            event_id=normalized.event_id,
            deduplicated=deduplicated,
            status=lead.status,
            score=lead.score,
            confidence=lead.confidence,
            reason=lead.reason,
            routing_action=routing_action,
            outbound_message=outbound_message,
            clarifying_questions=extracted.clarifying_questions,
            guardrails=guardrails,
            extracted=extracted,
            scoring_breakdown=scoring.breakdown,
            latency_ms=latency_ms,
            estimated_cost_usd=float(llm_meta.get("estimated_cost_usd", 0.0)),
            model_used=str(llm_meta.get("model_name", self.provider.model_name)),
            prompt_version=active_prompt,
            repair_attempts=int(llm_meta.get("repair_attempts", 0)),
        )

        self._write_audit(
            normalized,
            lead,
            outcome,
            extracted.model_dump(mode="json"),
            int(llm_meta.get("tokens_in", 0)),
            int(llm_meta.get("tokens_out", 0)),
            float(llm_meta.get("estimated_cost_usd", 0.0)),
            int(llm_meta.get("repair_attempts", 0)),
        )
        self.crm.save_idempotent_outcome(normalized.idempotency_key, outcome)
        return outcome

    def _route_and_act(
        self,
        *,
        lead: LeadRecord,
        normalized: NormalizedLead,
        scoring_tier: LeadScoreTier,
        confidence: float,
        clarifying_questions: list[str],
        bypass_cooldown: bool,
        raw_payload: dict[str, Any],
    ) -> tuple[RoutingAction, Optional[str]]:
        """Determine routing action, execute constrained follow-up or handover, and transition FSM."""
        # Rule 1: Low-confidence leads go to Human Review (unless clearly Cold spam/out-of-scope)
        is_low_conf = confidence < self.settings.low_confidence_threshold
        if is_low_conf and scoring_tier != LeadScoreTier.COLD:
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.HANDED_OVER,
                actor="router",
                reason=f"Low confidence ({confidence:.2f} < {self.settings.low_confidence_threshold}); human review.",
            )
            lead.activity_history.append(evt)
            lead.owner = "human-review-queue"
            lead.handover_reason = f"Low scoring confidence ({confidence:.2f})"
            return RoutingAction.HUMAN_HANDOVER, None

        # Rule 2: Hot leads trigger automated Teams / Google Meet booking conversation
        if scoring_tier == LeadScoreTier.HOT:
            msg = build_meeting_booking_message(
                lead.contact_details.get("full_name"),
                lead.extracted_fields.need_summary if lead.extracted_fields else None,
                clarifying_questions[:1],
            )
            sent_ok = self._deliver_safely(lead, msg, bypass_cooldown, raw_payload)
            if sent_ok:
                lead.status, evt = LeadStateMachine.transition(
                    lead.status,
                    LeadStatus.FOLLOW_UP_SENT,
                    actor="router",
                    reason="Hot lead: sent Teams/Google Meet consultation booking invite.",
                )
                lead.activity_history.append(evt)
                lead.owner = "ai-scheduler"
                return RoutingAction.BOOK_MEETING, msg
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.HANDED_OVER,
                actor="router",
                reason="Hot lead delivery blocked/failed; handed to human sales rep.",
            )
            lead.activity_history.append(evt)
            lead.owner = "human-sales-rep"
            return RoutingAction.HUMAN_HANDOVER, None

        # Rule 3: Warm leads -> clarifying questions if critical info missing, else personalized follow-up
        if scoring_tier == LeadScoreTier.WARM:
            if normalized.no_reply_after_clarification:
                lead.status, evt = LeadStateMachine.transition(
                    lead.status,
                    LeadStatus.NURTURE,
                    actor="router",
                    reason="Warm lead did not reply to clarification; moved to nurture.",
                )
                lead.activity_history.append(evt)
                return RoutingAction.LOW_TOUCH_NURTURE, None

            has_missing = bool(
                lead.extracted_fields and len(lead.extracted_fields.missing_critical_fields) >= 2
            )
            action = (
                RoutingAction.ASK_CLARIFYING_QUESTIONS
                if has_missing
                else RoutingAction.SEND_FOLLOWUP
            )
            msg = (
                build_clarifying_message(lead.contact_details.get("full_name"), clarifying_questions)
                if has_missing
                else build_warm_followup_message(
                    lead.contact_details.get("full_name"),
                    lead.extracted_fields.need_summary if lead.extracted_fields else None,
                    clarifying_questions,
                )
            )
            if self._deliver_safely(lead, msg, bypass_cooldown, raw_payload):
                lead.status, evt = LeadStateMachine.transition(
                    lead.status,
                    LeadStatus.FOLLOW_UP_SENT,
                    actor="router",
                    reason=f"Warm lead: executed {action.value}.",
                )
                lead.activity_history.append(evt)
                return action, msg

            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.HANDED_OVER,
                actor="router",
                reason="Warm follow-up blocked/failed; handed to human.",
            )
            lead.activity_history.append(evt)
            return RoutingAction.HUMAN_HANDOVER, None

        # Rule 4: Cold leads -> Low-touch nurture (if genuine exploratory) or Park (spam/student/out-of-scope)
        neg = lead.extracted_fields.negative_signals if lead.extracted_fields else []
        if neg or (lead.extracted_fields and lead.extracted_fields.need_clarity == "out_of_scope"):
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.PARKED,
                actor="router",
                reason=f"Cold/disqualified signals ({neg}); parked without outreach.",
            )
            lead.activity_history.append(evt)
            return RoutingAction.PARK, None

        # Ambiguous / very low confidence Cold without strong negative signal -> human review if super unclear, else low-touch nurture
        if is_low_conf:
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.HANDED_OVER,
                actor="router",
                reason=f"Ambiguous Cold/low-confidence ({confidence:.2f}); queued for human triage.",
            )
            lead.activity_history.append(evt)
            lead.owner = "human-review-queue"
            return RoutingAction.HUMAN_HANDOVER, None

        nurture_msg = build_nurture_message(lead.contact_details.get("full_name"))
        if self._deliver_safely(lead, nurture_msg, bypass_cooldown, raw_payload):
            lead.status, evt = LeadStateMachine.transition(
                lead.status,
                LeadStatus.NURTURE,
                actor="router",
                reason="Cold exploratory lead: sent low-touch nurture message.",
            )
            lead.activity_history.append(evt)
            return RoutingAction.LOW_TOUCH_NURTURE, nurture_msg

        lead.status, evt = LeadStateMachine.transition(
            lead.status, LeadStatus.PARKED, actor="router", reason="Nurture skipped; parked."
        )
        lead.activity_history.append(evt)
        return RoutingAction.PARK, None

    def _deliver_safely(
        self,
        lead: LeadRecord,
        message: str,
        bypass_cooldown: bool,
        raw_payload: dict[str, Any],
    ) -> bool:
        try:
            receipt = self.delivery.send_message(lead, message, bypass_cooldown=bypass_cooldown)
            if receipt.sent:
                lead.automated_messages_sent += 1
                lead.last_contacted_at = utc_now()
                lead.last_message_sent = message
                lead.activity_history.append(
                    ActivityEvent(
                        event_type="outbound_sent",
                        actor="delivery_gateway",
                        summary=f"Sent message ({receipt.status}) to {receipt.masked_recipient or 'channel'}.",
                    )
                )
                return True
            lead.activity_history.append(
                ActivityEvent(
                    event_type="outbound_blocked",
                    actor="delivery_gateway",
                    summary=receipt.reason,
                )
            )
            return False
        except (DeliveryBlockedError, DeliveryTransientError) as exc:
            self.crm.enqueue_dlq(
                DeadLetterItem(
                    event_id=lead.id,
                    stage="delivery",
                    error_message=str(exc),
                    payload=raw_payload,
                )
            )
            return False

    def replay_dlq(self) -> list[dict[str, Any]]:
        """Replay unresolved Dead Letter Queue items."""
        results: list[dict[str, Any]] = []
        for item in self.crm.list_dlq(include_resolved=False):
            try:
                outcome = self.process_webhook(item.payload, bypass_cooldown=True)
                self.crm.mark_dlq_resolved(item.dlq_id)
                results.append({"dlq_id": item.dlq_id, "status": "resolved", "lead_id": outcome.lead_id})
            except Exception as exc:  # noqa: BLE001
                self.crm.mark_dlq_resolved(item.dlq_id, increment_retry=True)
                results.append({"dlq_id": item.dlq_id, "status": "retry_failed", "error": str(exc)})
        return results

    @staticmethod
    def _merge_contact_details(lead: LeadRecord, normalized: NormalizedLead) -> None:
        updates = {
            "full_name": normalized.full_name,
            "email": normalized.email,
            "phone": normalized.phone,
            "instagram_handle": normalized.instagram_handle,
            "company": normalized.company,
            "location": normalized.location,
        }
        for key, val in updates.items():
            if val and not lead.contact_details.get(key):
                lead.contact_details[key] = val

    @staticmethod
    def _merge_extracted_contacts(lead: LeadRecord, extracted: Any) -> None:
        if extracted.company and not lead.contact_details.get("company"):
            lead.contact_details["company"] = extracted.company
        if extracted.location and not lead.contact_details.get("location"):
            lead.contact_details["location"] = extracted.location
        if extracted.contact_email and not lead.contact_details.get("email"):
            lead.contact_details["email"] = extracted.contact_email
        if extracted.contact_phone and not lead.contact_details.get("phone"):
            lead.contact_details["phone"] = extracted.contact_phone

    def _write_audit(
        self,
        normalized: NormalizedLead,
        lead: LeadRecord,
        outcome: WorkflowOutcome,
        model_output: dict[str, Any],
        tokens_in: int,
        tokens_out: int,
        cost_usd: float,
        repair_attempts: int,
    ) -> None:
        masked_contact = {
            "email": mask_email(lead.contact_details.get("email")),
            "phone": mask_phone(lead.contact_details.get("phone")),
            "instagram_handle": lead.contact_details.get("instagram_handle"),
        }
        entry = AuditLogEntry(
            lead_id=lead.id,
            event_id=normalized.event_id,
            masked_input=mask_pii_in_text(normalized.raw_message),
            model_name=outcome.model_used,
            prompt_version=outcome.prompt_version,
            model_output=model_output,
            decision={
                "score": outcome.score.value if outcome.score else None,
                "confidence": outcome.confidence,
                "status": outcome.status.value,
                "masked_contact": masked_contact,
            },
            action_taken=outcome.routing_action.value,
            latency_ms=outcome.latency_ms,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            estimated_cost_usd=cost_usd,
            repair_attempts=repair_attempts,
        )
        self.crm.add_audit_log(entry)
