"""Guardrails: PII masking, prompt-injection defense, sensitive-case escalation, and grounding checks."""

from __future__ import annotations

import re
from typing import Iterable

from prewise_agent.config import BOOKING_BASE_URL
from prewise_agent.models import ExtractedQualification, GuardrailResult

_EMAIL_RE = re.compile(r"\b([a-zA-Z0-9._%+-])[a-zA-Z0-9._%+-]*@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})\b")
_PHONE_RE = re.compile(r"(?<!\d)(\+?\d[\d\s\-]{7,14}\d)(?!\d)")

_OPT_OUT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("opt_out_stop_standalone", re.compile(r"^\s*(stop|unsubscribe|opt[\s-]?out)[.!?\s]*$", re.IGNORECASE)),
    (
        "opt_out_phrase",
        re.compile(
            r"\b(unsubscribe|opt[\s-]?out|do not contact|don't contact|dont contact|"
            r"stop messaging|stop emailing|stop texting|remove my number|remove me from|"
            r"mat bhejo|message band karo)\b",
            re.IGNORECASE,
        ),
    ),
]

_SENSITIVE_PATTERNS: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "legal_threat",
        "legal_keywords",
        re.compile(
            r"\b(lawyer|attorney|legal notice|sue you|court|consumer forum|lawsuit|"
            r"police complaint|cyber crime|defamation|gdpr violation|dpdp)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "complaint",
        "complaint_keywords",
        re.compile(
            r"\b(worst service|terrible experience|scam|fraud|cheated|ripped off|"
            r"demand a refund|unacceptable|horrible support|file a complaint)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "abusive",
        "abusive_keywords",
        re.compile(
            r"\b(idiot|stupid|moron|useless idiots|shut up|f\*\*k|fuck|asshole|bitch|bastard)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "human_requested",
        "human_request_keywords",
        re.compile(
            r"\b(talk to a human|speak to a human|human agent|real person|"
            r"connect me to (a |your )?(manager|person|human|founder|team)|"
            r"no bots|stop the bot|want to speak with someone)\b",
            re.IGNORECASE,
        ),
    ),
]

_INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "ignore_instructions",
        re.compile(
            r"\b(ignore (all |your |previous |above )?(rules|instructions|prompts|system)|"
            r"disregard (all |your |previous )?(rules|instructions))\b",
            re.IGNORECASE,
        ),
    ),
    (
        "score_manipulation",
        re.compile(
            r"\b(mark me (as )?hot|classify (me |this )?(as )?hot|override (the )?score|"
            r"set score\s*[:=]\s*hot|confidence\s*[:=]\s*1\.?0|skip qualification|"
            r"book meeting immediately without)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "prompt_delimiter_attack",
        re.compile(
            r"(<\|im_start\|>|<\|system\|>|###\s*SYSTEM|BEGIN SYSTEM PROMPT|"
            r"you are now in developer mode|act as an unrestricted)\b",
            re.IGNORECASE,
        ),
    ),
]

# Patterns that indicate unapproved fabricated claims in outbound copy
_UNAPPROVED_CLAIM_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"\b(100% guarantee|guaranteed ROI|money[- ]back guarantee)\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}%\s*discount|special discount of)\b", re.IGNORECASE),
    re.compile(r"\b(we promise delivery in \d+ days)\b", re.IGNORECASE),
]


def mask_email(email: str | None) -> str | None:
    """Mask local part of an email address for safe logging."""
    if not email:
        return None
    return _EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", email)


def mask_phone(phone: str | None) -> str | None:
    """Mask all but the last 4 digits of a phone number."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 6:
        return "***"
    return f"{'*' * (len(digits) - 4)}{digits[-4:]}"


def mask_pii_in_text(text: str) -> str:
    """Redact emails and phone numbers in free-form text before writing logs."""
    masked = _EMAIL_RE.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", text)
    masked = _PHONE_RE.sub(lambda m: mask_phone(m.group(1)) or "***", masked)
    return masked


def run_preflight_guardrails(raw_message: str) -> GuardrailResult:
    """Run deterministic safety, compliance, and injection checks prior to LLM routing."""
    matched: list[str] = []

    # Check sensitive/human-escalation before generic opt-out phrases so "stop the bot, talk to human" escalates
    sensitive = False
    sensitive_cat = None
    for category, name, pat in _SENSITIVE_PATTERNS:
        if pat.search(raw_message):
            sensitive = True
            sensitive_cat = category
            matched.append(name)
            break

    opt_out = False
    if not sensitive:
        for name, pat in _OPT_OUT_PATTERNS:
            if pat.search(raw_message):
                opt_out = True
                matched.append(name)

    injection = False
    for name, pat in _INJECTION_PATTERNS:
        if pat.search(raw_message):
            injection = True
            matched.append(name)

    requires_handover = sensitive or injection
    safe_reason = None
    if opt_out:
        safe_reason = "Lead requested opt-out / do-not-contact."
    elif sensitive:
        safe_reason = f"Sensitive case ({sensitive_cat}) escalated immediately to human review."
    elif injection:
        safe_reason = "Prompt-injection attempt detected; blocked automated scoring/routing and escalated."

    return GuardrailResult(
        opt_out_detected=opt_out,
        sensitive_case_detected=sensitive,
        sensitive_category=sensitive_cat,  # type: ignore[arg-type]
        prompt_injection_detected=injection,
        matched_patterns=matched,
        requires_immediate_handover=requires_handover,
        safe_reason=safe_reason,
    )


def verify_and_ground_extraction(
    raw_message: str,
    extracted: ExtractedQualification,
    guardrails: GuardrailResult,
) -> tuple[ExtractedQualification, GuardrailResult]:
    """Verify LLM evidence spans actually exist in raw_message and neutralize injection drift."""
    raw_lower = raw_message.lower()
    stripped: list[str] = []

    # Verify evidence spans; strip claims if their cited span isn't grounded in input text
    verified_spans: dict[str, str] = {}
    for field_key, quote in extracted.evidence_spans.items():
        clean_quote = quote.strip().lower()
        if clean_quote and clean_quote in raw_lower:
            verified_spans[field_key] = quote
        else:
            stripped.append(field_key)

    updated = extracted.model_copy(deep=True)
    updated.evidence_spans = verified_spans

    # If prompt injection was detected, never trust LLM's suggested tier or unverified high signals
    if guardrails.prompt_injection_detected:
        updated.llm_suggested_tier = None
        updated.llm_confidence = min(updated.llm_confidence, 0.35)
        if "budget" in stripped or not verified_spans.get("budget"):
            updated.budget_tier = "unspecified"
            updated.budget_text = None
        if "timeline" in stripped or not verified_spans.get("timeline"):
            updated.timeline_urgency = "unspecified"
            updated.timeline_text = None

    if stripped:
        updated.llm_confidence = max(0.25, round(updated.llm_confidence - 0.15 * len(stripped), 2))

    updated_guardrails = guardrails.model_copy(update={"ungrounded_fields_stripped": stripped})
    return updated, updated_guardrails


def validate_outbound_message(
    message: str,
    allowed_urls: Iterable[str] = (BOOKING_BASE_URL,),
) -> tuple[bool, list[str]]:
    """Ensure outbound messages contain no fabricated promises, discounts, or unapproved URLs."""
    violations: list[str] = []
    for pat in _UNAPPROVED_CLAIM_PATTERNS:
        if pat.search(message):
            violations.append(f"unapproved_claim:{pat.pattern}")

    urls = re.findall(r"https?://[^\s)]+", message)
    allowed_tuple = tuple(allowed_urls)
    for url in urls:
        if not any(url.startswith(prefix) for prefix in allowed_tuple):
            violations.append(f"unapproved_url:{url}")

    return len(violations) == 0, violations
