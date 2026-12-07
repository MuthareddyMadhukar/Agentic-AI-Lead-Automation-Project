# Engineering Reflection — Limitations, Cost/Latency & Next Steps

## 1. Current Limitations
1. **Webhook & Channel Simulation**: Instagram Graph API webhooks and outbound email/WhatsApp delivery run via local webhook payloads and a simulated delivery log by default (`DELIVERY_MODE=simulated`), with optional SMTP/Telegram hooks ready. Real Meta Business verification and WhatsApp Business Cloud API templates are required for production IG DM replies.
2. **Offline Local NLP vs. Live Frontier LLM**: By default (`LLM_PROVIDER=auto` with no API keys set), the system falls back to `LocalRuleNLPProvider` so CI tests and offline demos run deterministically at \$0 cost. While `LocalRuleNLPProvider` handles English and common Hinglish patterns well, complex multi-turn nuance or unfamiliar regional languages benefit from enabling `GeminiProvider` (`gemini-2.5-flash`) or `OpenAICompatibleProvider` (`gpt-4o-mini`).
3. **Single-Turn Evaluation Dataset**: Our 38-lead evaluation harness tests single-turn webhooks, cross-channel merges, and `no_reply_after_clarification` flags, rather than multi-week asynchronous drip conversations.

## 2. Cost & Latency Profile
- **Local Deterministic Baseline (`local-rule-nlp`)**: Mean **9.0 ms/lead** (p95 **13.6 ms**), **\$0.000/lead** — suitable for ultra-low-latency pre-filtering or zero-budget environments.
- **Live Cloud LLM (`gemini-2.5-flash` / `gpt-4o-mini`)**: Typical payload (~650 input tokens + ~220 output tokens) costs **~\$0.00023 per lead** (under **\$0.25 per 1,000 leads**) with **400–1,200 ms** p50 latency, well inside a `< 5 second` speed-to-lead SLA. JSON repair retries add ~1 extra call on <2% of malformed outputs.

## 3. What I Would Build Next (Production Roadmap)
1. **Live Meta Webhook Verification & WhatsApp Cloud API**: Implement `X-Hub-Signature-256` HMAC verification and Meta OAuth token refresh for real Instagram DMs + WhatsApp template follow-ups.
2. **Langfuse / OpenTelemetry Tracing**: Export span-level traces (normalization, guardrail latency, LLM tokens, rubric score) to Langfuse for production drift monitoring.
3. **Automated Calibration from Human Feedback**: Use the `feedback_events` table we already built to run weekly threshold optimization (`hot_score_threshold`, `low_confidence_threshold`) and few-shot prompt updates whenever sales outcomes diverge from predicted tiers.
4. **Google Calendar / MS Teams Free-Busy Sync**: Replace static `APPROVED_MEETING_SLOTS` with live Google Calendar / Microsoft Graph availability checks and automatic `.ics` invite dispatch.
