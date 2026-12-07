# Lead Scoring Rubric — Prewise Technology Services

## 1. Why This Rubric Fits a Small Technology-Services Business

A technology-services agency (custom web/mobile apps, AI automation, CRM/ERP integration) does not sell fixed-price self-serve SaaS—it sells engineering capacity. Every discovery call costs senior engineering/founder time (~30 minutes). Therefore, lead quality depends on five practical dimensions:
1. **Need Clarity (0–25 pts)**: Can we scope a real software/AI deliverable, or is it vague / out-of-scope?
2. **Budget Readiness (0–25 pts)**: Does the buyer have commercial budget aligned with agency delivery (`>= ₹3L / $5K` high, `₹50K–2.9L / $1K–4.9K` mid), or are they asking for free/student work?
3. **Timeline Urgency (0–25 pts)**: Urgent buyers (`this week`, `next week`, `jaldi`, `agle hafte`) convert fastest and leak to competitors if delayed.
4. **Decision-Maker Authority (0–15 pts)**: Founders, CTOs, Directors, and business owners can approve scope on a single call.
5. **Business & Contact Fit (0–10 pts)**: Verified email/phone + company/city context lowers friction to schedule a call.

## 2. Weighted Scoring Table (100 Points Max)

| Dimension | Signal Levels & Points |
|---|---|
| **Need Clarity (0–25)** | `clear` = 25 · `moderate` = 18 · `vague` = 8 · `out_of_scope` / `none` = 0 |
| **Budget Readiness (0–25)** | `explicit_high` (≥ ₹3L / $5K) = 25 · `explicit_mid` (₹50K–2.9L / $1K–4.9K) = 19 · `unspecified` = 8 · `explicit_low` = 4 |
| **Timeline Urgency (0–25)** | `urgent` (days/weeks/ASAP) = 25 · `near_term` (1–2 months/quarter) = 17 · `unspecified` = 7 · `exploratory` = 4 |
| **Decision Authority (0–15)** | `decision_maker=True` (Founder/CTO/Director/Owner) = 15 · `unknown` = 6 · `decision_maker=False` (student/intern) = 2 |
| **Contact & Business Fit (0–10)** | Email (+4) · Phone (+3) · Company or Location (+3) |
| **Disqualifying Penalties** | Student/Job-seeker/Spam/Just-browsing (-30) · Low-budget (-10) · No-reply after clarification (-12) |

## 3. Tier Thresholds & Asymmetric Safeguards

| Tier | Score Threshold & Rule | Automated Action |
|---|---|---|
| **Hot** | `Total >= 68` **AND** at least one hard commitment (`urgent` timeline OR `explicit_mid/high` budget) — **OR** Recall Override (`>= 56`, `urgent` timeline + `clear/moderate` need + (`decision_maker` OR `explicit_mid/high` budget)) | Immediate Teams / Google Meet consultation booking message with approved slots |
| **Warm** | `38 <= Total < 68` (or `>= 68` without hard commitment, e.g., unspecified budget & non-urgent timeline) | Personalized follow-up + max 2 clarifying questions (or low-touch nurture if unanswered) |
| **Cold** | `Total < 38` OR opt-out / prompt-injection neutralized | Low-touch nurture (if genuine exploratory) or `Parked` (student/spam/low-budget) |

## 4. Calibrated Confidence & Human Handover Gate

$$\text{Confidence} = \text{clip}_{[0.15, 0.97]}\Big(0.55 \cdot c_{\text{llm}} + 0.35 \cdot c_{\text{completeness}} + c_{\text{grounding}} - p_{\text{ambiguity/sensitive}}\Big)$$

- **Low-Confidence Gate (`confidence < 0.60`)**: Ambiguous leads (e.g., `"Hi"`, `"Price??"`, `"Call me"`) are **never** auto-pitched; they route to `Handed Over` (`human-review-queue`).
- **Sensitive / Injection Override**: Legal threats, complaints, abuse, human requests, and prompt injections bypass automated follow-up and route immediately to `Handed Over`.
