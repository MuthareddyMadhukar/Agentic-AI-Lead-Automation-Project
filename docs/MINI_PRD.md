# Mini PRD — Prewise Agentic AI Lead Automation

## 1. Problem Statement
Prewise receives inbound enquiries from Instagram (DMs, post comments, Lead Ad forms) and its website contact form. Manual triage requires a team member to read each message, judge intent inconsistently, copy-paste details into a spreadsheet, and decide whom to chase. High-intent buyers wait hours or drop off while sales staff spend time on student, spam, and vague enquiries.

## 2. Target Users
1. **Founder / Sales Lead (Primary Beneficiary)**: Wants Hot leads to receive an immediate consultation booking link (Google Meet / Teams) and wants an organized human handover queue for complex/sensitive cases.
2. **Operations / Marketing Coordinator**: Wants clean, de-duplicated CRM records across Instagram and Website with full auditability and opt-out compliance.
3. **Prospective Client (End User)**: Expects a fast, helpful, non-spammy response with at most 1–2 relevant clarifying questions or direct booking options.

## 3. Automation vs. Human Ownership Boundary

| Stage / Case | Automated Agent Owns | Human Owns |
|---|---|---|
| **Capture & Normalization** | 100% automated ingestion, phone/email canonicalization, cross-channel dedup, idempotency | N/A |
| **Qualification & Scoring** | Structured extraction (`need`, `budget`, `timeline`, `authority`), 100-pt rubric scoring, confidence calibration | Periodic calibration via sales outcome feedback (`qualified_hot` / `disqualified_cold`) |
| **Hot Leads (High Confidence)** | Sends approved Teams/Google Meet consultation booking slots immediately | Conducts the consultation call, scopes custom pricing, closes deal |
| **Warm Leads (High Confidence)** | Sends personalized follow-up + max 2 clarifying questions | Steps in once prospect replies with scope/budget or hits max-auto-message cap |
| **Cold Leads** | Parks student/spam/low-budget leads; sends low-touch nurture to exploratory leads | None unless prospect re-engages |
| **Low Confidence (< 0.60)** | Flags as `Handed Over`, drafts summary & missing fields | Reviews and decides whether to engage or close |
| **Sensitive & Adversarial** | Immediately blocks automation, locks `Opted-out`, or escalates legal/complaint/human requests | Handles all legal, complaint, or explicit human escalation tickets |

## 4. Success Metrics & Targets

| Metric | Definition | Target |
|---|---|---|
| **Speed-to-Lead** | Median time from webhook receipt to CRM record + first Hot/Warm response | `< 5 seconds` (vs. hours manually) |
| **Hot-Lead Recall** | % of true Hot leads correctly classified as Hot (never missed) | `>= 95%` (100% on 38-lead eval set) |
| **Handover Acceptance Rate** | % of `Handed Over` leads that human reviewers confirm genuinely needed human attention | `>= 85%` |
| **Duplicate / Idempotency Error Rate** | % of cross-channel or replayed webhooks creating duplicate CRM rows or double messages | `0%` |
| **Compliance Violation Rate** | Automated messages sent to `Opted-out` leads or containing unapproved pricing/promises | `0%` |

## 5. Risks & Mitigations
- **Risk 1: False-negative on Hot leads (missed revenue)** -> *Mitigation*: Asymmetric Hot-lead recall override in `scoring.py` for urgent decision-makers/budgeted buyers even when one field is missing.
- **Risk 2: Hallucinated pricing or availability promises** -> *Mitigation*: Zero free-form LLM generation for final outbound copy; deterministic templates + `validate_outbound_message()` regex/URL guard.
- **Risk 3: Prompt injection manipulating score** -> *Mitigation*: XML data delimiters + deterministic pre-flight injection detector + verbatim `evidence_spans` grounding check + immediate human handover.
- **Risk 4: LLM provider outage or malformed JSON** -> *Mitigation*: Exponential backoff retry + validation-error repair loop + persistent Dead-Letter Queue (`error_queue`) with safe human fallback and replay.
