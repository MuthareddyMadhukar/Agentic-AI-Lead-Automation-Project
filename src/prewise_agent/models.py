"""Domain schemas and Pydantic v2 contracts for the Prewise Lead Workflow."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class LeadSource(str, Enum):
    INSTAGRAM_DM = "instagram_dm"
    INSTAGRAM_COMMENT = "instagram_comment"
    INSTAGRAM_LEAD_FORM = "instagram_lead_form"
    WEBSITE_FORM = "website_form"


class LeadStatus(str, Enum):
    NEW = "New"
    QUALIFYING = "Qualifying"
    SCORED = "Scored"
    FOLLOW_UP_SENT = "Follow-up Sent"
    NURTURE = "Nurture"
    PARKED = "Parked"
    HANDED_OVER = "Handed Over"
    CLOSED = "Closed"
    OPTED_OUT = "Opted-out"


class LeadScoreTier(str, Enum):
    HOT = "Hot"
    WARM = "Warm"
    COLD = "Cold"


class RoutingAction(str, Enum):
    BOOK_MEETING = "book_meeting"
    SEND_FOLLOWUP = "send_followup"
    ASK_CLARIFYING_QUESTIONS = "ask_clarifying_questions"
    LOW_TOUCH_NURTURE = "low_touch_nurture"
    PARK = "park"
    HUMAN_HANDOVER = "human_handover"
    BLOCK_OPTED_OUT = "block_opted_out"
    NO_OP_DUPLICATE = "no_op_duplicate"


class NormalizedLead(BaseModel):
    """Canonical normalized lead payload produced by the Capture stage."""

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    idempotency_key: str
    source: LeadSource
    channel_user_id: Optional[str] = None
    full_name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    instagram_handle: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    raw_message: str
    language_hint: str = "en"
    received_at: datetime = Field(default_factory=utc_now)
    no_reply_after_clarification: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


class ExtractedQualification(BaseModel):
    """Schema-validated LLM extraction output for lead qualification."""

    need_summary: Optional[str] = Field(
        default=None, description="Concise summary of the business/tech need."
    )
    need_clarity: Literal["clear", "moderate", "vague", "out_of_scope", "none"] = "none"
    budget_text: Optional[str] = None
    budget_tier: Literal["explicit_high", "explicit_mid", "explicit_low", "unspecified"] = (
        "unspecified"
    )
    timeline_text: Optional[str] = None
    timeline_urgency: Literal["urgent", "near_term", "exploratory", "unspecified"] = (
        "unspecified"
    )
    decision_maker: Optional[bool] = None
    role_or_title: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    language: Literal["en", "hinglish", "hi", "other"] = "en"
    intent_signals: list[str] = Field(default_factory=list)
    negative_signals: list[str] = Field(default_factory=list)
    evidence_spans: dict[str, str] = Field(
        default_factory=dict,
        description="Exact verbatim substrings from the message supporting need/budget/timeline/authority.",
    )
    missing_critical_fields: list[str] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    llm_suggested_tier: Optional[Literal["Hot", "Warm", "Cold"]] = None
    llm_confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    llm_reason: str = ""

    @field_validator("clarifying_questions")
    @classmethod
    def cap_clarifying_questions(cls, v: list[str]) -> list[str]:
        """Keep at most 2 concise clarifying questions to avoid prospect fatigue."""
        return [q.strip() for q in v if q and q.strip()][:2]


class GuardrailResult(BaseModel):
    """Result of deterministic + grounded safety/compliance checks."""

    opt_out_detected: bool = False
    sensitive_case_detected: bool = False
    sensitive_category: Optional[
        Literal["legal_threat", "complaint", "abusive", "human_requested"]
    ] = None
    prompt_injection_detected: bool = False
    matched_patterns: list[str] = Field(default_factory=list)
    ungrounded_fields_stripped: list[str] = Field(default_factory=list)
    requires_immediate_handover: bool = False
    safe_reason: Optional[str] = None


class ScoringBreakdown(BaseModel):
    """Transparent component scores for the 100-point services rubric."""

    need_score: int = Field(ge=0, le=25)
    budget_score: int = Field(ge=0, le=25)
    timeline_score: int = Field(ge=0, le=25)
    authority_score: int = Field(ge=0, le=15)
    fit_score: int = Field(ge=0, le=10)
    penalty_points: int = Field(default=0, ge=0, le=50)
    total_points: int = Field(ge=0, le=100)
    recall_override_applied: bool = False
    conservative_no_reply_applied: bool = False


class ScoringResult(BaseModel):
    """Final lead score, reason, calibrated confidence, and supporting signals."""

    tier: LeadScoreTier
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
    signals_used: list[str] = Field(default_factory=list)
    breakdown: ScoringBreakdown


class ActivityEvent(BaseModel):
    """Immutable CRM timeline entry."""

    timestamp: datetime = Field(default_factory=utc_now)
    event_type: str
    actor: str
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)


class AuditLogEntry(BaseModel):
    """Compliance & observability audit record."""

    audit_id: str = Field(default_factory=lambda: str(uuid4()))
    lead_id: Optional[str] = None
    event_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    masked_input: str
    model_name: str
    prompt_version: str
    model_output: dict[str, Any] = Field(default_factory=dict)
    decision: dict[str, Any] = Field(default_factory=dict)
    action_taken: str
    latency_ms: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    estimated_cost_usd: float = 0.0
    repair_attempts: int = 0


class LeadRecord(BaseModel):
    """Persistent CRM lead record."""

    id: str = Field(default_factory=lambda: f"lead_{uuid4().hex[:12]}")
    primary_source: LeadSource
    sources_seen: list[LeadSource] = Field(default_factory=list)
    contact_details: dict[str, Optional[str]] = Field(default_factory=dict)
    extracted_fields: Optional[ExtractedQualification] = None
    score: Optional[LeadScoreTier] = None
    reason: Optional[str] = None
    confidence: Optional[float] = None
    status: LeadStatus = LeadStatus.NEW
    owner: str = "ai-agent"
    automated_messages_sent: int = 0
    opted_out: bool = False
    last_contacted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    activity_history: list[ActivityEvent] = Field(default_factory=list)
    last_message_sent: Optional[str] = None
    handover_reason: Optional[str] = None


class WorkflowOutcome(BaseModel):
    """Structured result returned by LeadWorkflow.process_webhook."""

    lead_id: str
    event_id: str
    deduplicated: bool = False
    idempotent_replay: bool = False
    status: LeadStatus
    score: Optional[LeadScoreTier] = None
    confidence: Optional[float] = None
    reason: Optional[str] = None
    routing_action: RoutingAction
    outbound_message: Optional[str] = None
    clarifying_questions: list[str] = Field(default_factory=list)
    guardrails: GuardrailResult = Field(default_factory=GuardrailResult)
    extracted: Optional[ExtractedQualification] = None
    scoring_breakdown: Optional[ScoringBreakdown] = None
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0
    model_used: str = "local-rule-nlp"
    prompt_version: str = "v2_hardened"
    repair_attempts: int = 0
    queued_to_dlq: bool = False
    error: Optional[str] = None


class DeadLetterItem(BaseModel):
    """Failed stage item queued for retry/replay."""

    dlq_id: str = Field(default_factory=lambda: f"dlq_{uuid4().hex[:10]}")
    event_id: str
    stage: str
    error_message: str
    payload: dict[str, Any]
    retry_count: int = 0
    resolved: bool = False
    created_at: datetime = Field(default_factory=utc_now)


class FeedbackEvent(BaseModel):
    """Human outcome feedback used to track and calibrate scoring accuracy."""

    feedback_id: str = Field(default_factory=lambda: f"fb_{uuid4().hex[:10]}")
    lead_id: str
    predicted_tier: Optional[LeadScoreTier] = None
    actual_outcome: Literal["qualified_hot", "warm_engaged", "disqualified_cold", "spam"]
    human_notes: str = ""
    reviewer: str = "sales-rep"
    created_at: datetime = Field(default_factory=utc_now)
