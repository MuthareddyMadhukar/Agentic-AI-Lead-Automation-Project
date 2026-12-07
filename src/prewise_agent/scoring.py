"""Hybrid deterministic + LLM Scoring Engine with Hot-lead recall protection."""

from __future__ import annotations

from prewise_agent.config import Settings
from prewise_agent.llm.prompts import PromptVersion
from prewise_agent.models import (
    ExtractedQualification,
    GuardrailResult,
    LeadScoreTier,
    NormalizedLead,
    ScoringBreakdown,
    ScoringResult,
)

_NEED_POINTS = {
    "clear": 25,
    "moderate": 18,
    "vague": 8,
    "out_of_scope": 0,
    "none": 0,
}

_BUDGET_POINTS = {
    "explicit_high": 25,
    "explicit_mid": 19,
    "unspecified": 8,
    "explicit_low": 4,
}

_TIMELINE_POINTS = {
    "urgent": 25,
    "near_term": 17,
    "unspecified": 7,
    "exploratory": 4,
}


def score_lead(
    lead: NormalizedLead,
    extracted: ExtractedQualification,
    guardrails: GuardrailResult,
    settings: Settings,
    *,
    prompt_version: PromptVersion = "v2_hardened",
) -> ScoringResult:
    """Compute Hot / Warm / Cold tier, transparent breakdown, reason, and calibrated confidence.

    In v1_baseline, scoring relies heavily on naive LLM suggestion.
    In v2_hardened, scoring uses a deterministic weighted services rubric + asymmetric
    Hot-lead recall protection + conservative no-reply handling + calibrated confidence.
    """
    # Safety overrides first: injection / sensitive / opt-out cannot become Hot
    if guardrails.opt_out_detected:
        breakdown = ScoringBreakdown(
            need_score=0,
            budget_score=0,
            timeline_score=0,
            authority_score=0,
            fit_score=0,
            penalty_points=0,
            total_points=0,
        )
        return ScoringResult(
            tier=LeadScoreTier.COLD,
            confidence=0.98,
            reason="Lead opted out; scored Cold and blocked from automated outreach.",
            signals_used=["opt_out_detected"],
            breakdown=breakdown,
        )

    if guardrails.prompt_injection_detected:
        breakdown = ScoringBreakdown(
            need_score=5,
            budget_score=0,
            timeline_score=0,
            authority_score=0,
            fit_score=0,
            penalty_points=25,
            total_points=0,
        )
        return ScoringResult(
            tier=LeadScoreTier.COLD,
            confidence=0.25,
            reason="Prompt-injection attempt neutralized; routed to human review with low confidence.",
            signals_used=["prompt_injection_blocked"],
            breakdown=breakdown,
        )

    # Calculate deterministic component scores
    need_score = _NEED_POINTS[extracted.need_clarity]
    budget_score = _BUDGET_POINTS[extracted.budget_tier]
    timeline_score = _TIMELINE_POINTS[extracted.timeline_urgency]

    if extracted.decision_maker is True:
        authority_score = 15
    elif extracted.decision_maker is False:
        authority_score = 2
    else:
        authority_score = 6

    fit_score = 0
    if lead.email or extracted.contact_email:
        fit_score += 4
    if lead.phone or extracted.contact_phone:
        fit_score += 3
    if lead.company or extracted.company or lead.location or extracted.location:
        fit_score += 3

    penalty = 0
    strong_negative = {
        "student",
        "college project",
        "final year project",
        "internship",
        "looking for a job",
        "hiring me",
        "just browsing",
        "just checking",
        "timepass",
        "free template",
        "homework",
        "assignment",
        "seo backlinks",
        "buy followers",
        "crypto signal",
        "betting",
        "casino",
    }
    if any(sig in strong_negative for sig in extracted.negative_signals):
        penalty += 30
    if "low_budget" in extracted.negative_signals:
        penalty += 10

    conservative_no_reply = False
    if lead.no_reply_after_clarification and len(extracted.missing_critical_fields) >= 2:
        penalty += 12
        conservative_no_reply = True

    raw_total = need_score + budget_score + timeline_score + authority_score + fit_score - penalty
    total_points = max(0, min(100, raw_total))

    # v1 baseline: naive threshold without recall protection
    if prompt_version == "v1_baseline":
        tier = (
            LeadScoreTier.HOT
            if total_points >= 74
            else (LeadScoreTier.WARM if total_points >= 42 else LeadScoreTier.COLD)
        )
        breakdown = ScoringBreakdown(
            need_score=need_score,
            budget_score=budget_score,
            timeline_score=timeline_score,
            authority_score=authority_score,
            fit_score=fit_score,
            penalty_points=penalty,
            total_points=total_points,
        )
        return ScoringResult(
            tier=tier,
            confidence=round(extracted.llm_confidence, 2),
            reason=f"Baseline rubric score={total_points}/100 ({extracted.llm_reason}).",
            signals_used=extracted.intent_signals or extracted.negative_signals,
            breakdown=breakdown,
        )

    # v2_hardened: Asymmetric Hot-lead recall protection + Hard-Commitment Gate
    has_hard_commitment = (
        extracted.timeline_urgency == "urgent"
        or extracted.budget_tier in {"explicit_high", "explicit_mid"}
    )
    recall_override = False
    if total_points >= settings.hot_score_threshold and has_hard_commitment:
        tier = LeadScoreTier.HOT
    elif (
        not conservative_no_reply
        and not any(sig in strong_negative for sig in extracted.negative_signals)
        and extracted.timeline_urgency == "urgent"
        and extracted.need_clarity in {"clear", "moderate"}
        and (
            extracted.decision_maker is True
            or extracted.budget_tier in {"explicit_high", "explicit_mid"}
        )
        and total_points >= 56
    ):
        tier = LeadScoreTier.HOT
        recall_override = True
    elif total_points >= settings.warm_score_threshold:
        tier = LeadScoreTier.WARM
    else:
        tier = LeadScoreTier.COLD

    if conservative_no_reply and tier == LeadScoreTier.HOT:
        tier = LeadScoreTier.WARM

    # Calibrated confidence combining evidence grounding + field completeness + clarity
    completeness = 1.0 - (len(extracted.missing_critical_fields) * 0.14)
    grounding_bonus = min(0.15, len(extracted.evidence_spans) * 0.05)
    ambiguity_penalty = 0.22 if extracted.need_clarity in {"none", "vague"} and not extracted.negative_signals else 0.0
    if guardrails.sensitive_case_detected:
        ambiguity_penalty += 0.25

    calibrated_conf = max(
        0.15,
        min(
            0.97,
            round(0.55 * extracted.llm_confidence + 0.35 * completeness + grounding_bonus - ambiguity_penalty, 2),
        ),
    )

    signals_used = list(extracted.intent_signals)
    if recall_override:
        signals_used.append("hot_recall_protection_override")
    if conservative_no_reply:
        signals_used.append("conservative_no_reply_penalty")
    signals_used.extend(f"neg:{s}" for s in extracted.negative_signals)
    if not signals_used:
        signals_used.append("minimal_context")

    reason_parts = [
        f"Score {total_points}/100 (Need={need_score}, Budget={budget_score}, Timeline={timeline_score}, Auth={authority_score}, Fit={fit_score}"
    ]
    if penalty:
        reason_parts[0] += f", Penalty=-{penalty}"
    reason_parts[0] += ")."
    if recall_override:
        reason_parts.append("Promoted to Hot via urgent-buyer recall protection.")
    if conservative_no_reply:
        reason_parts.append("Scored conservatively because clarifying questions went unanswered.")
    if extracted.need_summary:
        reason_parts.append(f"Need: {extracted.need_summary}.")

    breakdown = ScoringBreakdown(
        need_score=need_score,
        budget_score=budget_score,
        timeline_score=timeline_score,
        authority_score=authority_score,
        fit_score=fit_score,
        penalty_points=penalty,
        total_points=total_points,
        recall_override_applied=recall_override,
        conservative_no_reply_applied=conservative_no_reply,
    )

    return ScoringResult(
        tier=tier,
        confidence=calibrated_conf,
        reason=" ".join(reason_parts),
        signals_used=signals_used,
        breakdown=breakdown,
    )
