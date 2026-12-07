# Prewise Agentic AI Lead Automation

End-to-end agentic AI workflow that captures inbound leads from **Instagram** (DM, comment, Lead Ad form) and **Website** forms, normalizes them, enforces deterministic safety/compliance guardrails, de-duplicates across channels, qualifies via **schema-validated LLM extraction (with retry & repair)**, scores leads (`Hot / Warm / Cold`) with **Hot-lead recall protection**, executes constrained follow-ups or **human handover**, and logs a PII-masked audit trail.

---

## 1. Architecture & Stack Justification

| Layer | Choice | Why This Fits Prewise |
|---|---|---|
| **Language & Validation** | Python 3.14 + Pydantic v2 | Strict JSON Schema contracts (`ExtractedQualification`) with programmatic repair on malformed LLM outputs. |
| **LLM Strategy** | Multi-provider (`Gemini 2.5 Flash`, `OpenAI gpt-4o-mini`, `Ollama`, + `LocalRuleNLPProvider` offline fallback) | Zero-vendor lock-in; `gemini-2.5-flash` / `gpt-4o-mini` deliver ~\$0.00025/lead at <1.2s latency, while `LocalRuleNLPProvider` keeps CI/offline demos deterministic and \$0. |
| **Orchestration** | Deterministic Python FSM + Hybrid Scoring (`LeadWorkflow`) | Code—not prompts—owns state transitions (`LeadStateMachine`), idempotency, rate limits, opt-out locks, and rubric math. |
| **CRM & Storage** | SQLite (`prewise_crm.db`) + production [Supabase Postgres DDL](docs/supabase_schema.sql) | Zero-config local reproducibility with normalized `lead_identities` cross-channel dedup, `idempotency_keys`, `audit_logs`, `error_queue` (DLQ), and `feedback_events`. |
| **API & UI** | FastAPI + Streamlit Workbench | Production-style webhook endpoints (`/webhooks/instagram`, `/webhooks/website`) plus an interactive CRM, Simulator, Eval & Audit UI. |

---

## 2. Key Design Assumptions (Stated & Defended)

1. **Scoring Thresholds (`Hot >= 68`, `Warm >= 38`, `Cold < 38`) + Hard-Commitment Gate**:
   - A services agency cannot afford to waste senior engineers on unbudgeted exploratory calls (`noisy_04`), nor can it miss urgent buyers missing one field (`hot_05`). Hence `Hot` requires `>= 68` AND (`urgent` timeline OR `explicit_mid/high` budget), backed by an asymmetric recall override (`>= 56` for urgent decision-makers/budgeted buyers).
2. **Low-Confidence Handover Threshold (`confidence < 0.60`)**:
   - Ambiguous 1-liners (`"Hi"`, `"Price??"`) score `< 0.60` confidence and route to `Handed Over` (`human-review-queue`) rather than hallucinating a sales pitch.
3. **Clarifying Questions Cap (`<= 2`) & Conservative No-Reply Rule**:
   - Asking >2 questions in IG DM/email drops response rates. We cap at 2 questions via Pydantic validator and apply a `-12` penalty (capping at `Warm`) if unanswered (`no_reply_after_clarification=true`).
4. **Follow-Up Channel & Rate Limits (`MAX_AUTOMATED_MESSAGES_PER_LEAD = 3`, `60 min` cooldown)**:
   - Default `DELIVERY_MODE=simulated` logs approved messages cleanly (with optional SMTP/Telegram adapters in `delivery.py`) and enforces `Opted-out` locks in code.

---

## 3. Project Structure

```text
├── app/dashboard.py                 # Streamlit CRM, Live Simulator, Eval & Audit Workbench
├── data/
│   ├── synthetic_leads.json         # 38 labelled synthetic leads across all 7 categories
│   └── sample_webhooks/             # Sample Instagram DM, Lead Form, and Website payloads
├── docs/
│   ├── WORKFLOW_DIAGRAM.md          # Mermaid workflow & FSM diagrams
│   ├── SCORING_RUBRIC.md            # 1-page services scoring rubric
│   ├── PROMPT_PACK.md               # Versioned prompts (v1, v2, repair) & constrained templates
│   ├── EVALUATION_REPORT.md         # Metrics, confusion matrix, v1 vs v2 table & failure analysis
│   ├── MINI_PRD.md                  # 1-2 page Mini PRD
│   ├── REFLECTION.md                # Half-page engineering reflection
│   ├── DEMO_SCRIPT.md               # 3-5 min demo walkthrough guide
│   └── supabase_schema.sql          # Production Supabase Postgres DDL
├── eval/run_eval.py                 # Repeatable evaluation harness (JSON + Markdown report)
├── src/prewise_agent/
│   ├── api.py                       # FastAPI webhooks & CRM REST endpoints
│   ├── config.py                    # Env-driven Settings (no secrets in code)
│   ├── models.py                    # Pydantic v2 domain & extraction contracts
│   ├── normalizer.py                # Multi-channel payload normalizer
│   ├── state_machine.py             # Code-enforced LeadStatus FSM
│   ├── guardrails.py                # PII masking, injection/sensitive/opt-out & grounding guards
│   ├── scoring.py                   # 100-pt hybrid rubric + Hot-lead recall protection
│   ├── delivery.py                  # Rate-limited, opt-out-locked outbound gateway
│   ├── workflow.py                  # End-to-end orchestrator
│   ├── crm/                         # SQLite repository & cross-channel identity dedup
│   └── llm/                         # Gemini, OpenAI/Ollama, Local NLP & JSON repair loop
└── tests/                           # Pytest + FastAPI TestClient + Streamlit AppTest suite
```

---

## 4. Setup & How to Run

### Install dependencies (`uv` or `pip`)
```powershell
uv venv .venv --python 3.14
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
copy .env.example .env
```

### Run the Test Suite
```powershell
.venv\Scripts\pytest.exe -v
```

### Run the 38-Lead Evaluation Harness (`v1_baseline` vs `v2_hardened`)
```powershell
.venv\Scripts\python.exe -m eval.run_eval
```
Outputs are written to `eval/results/eval_results.json` and `eval/results/eval_report.md`.
To run the evaluation against a live LLM, set `LLM_PROVIDER=gemini` + `GEMINI_API_KEY=...` (or `LLM_PROVIDER=openai` + `OPENAI_API_KEY=...`) in `.env`.

### Launch the Streamlit CRM & Simulator Dashboard
```powershell
.venv\Scripts\streamlit.exe run app/dashboard.py
```

### Launch the FastAPI Webhook Server
```powershell
.venv\Scripts\uvicorn.exe prewise_agent.api:app --reload --port 8000
```

---

## 5. Deliverables Index

- **Workflow & FSM Diagram**: [docs/WORKFLOW_DIAGRAM.md](docs/WORKFLOW_DIAGRAM.md)
- **Prompt Pack & Schemas**: [docs/PROMPT_PACK.md](docs/PROMPT_PACK.md)
- **Scoring Rubric**: [docs/SCORING_RUBRIC.md](docs/SCORING_RUBRIC.md)
- **Evaluation Report**: [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md)
- **Mini PRD**: [docs/MINI_PRD.md](docs/MINI_PRD.md)
- **Reflection**: [docs/REFLECTION.md](docs/REFLECTION.md)
- **Demo Script**: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)
- **Supabase SQL Schema**: [docs/supabase_schema.sql](docs/supabase_schema.sql)

---

## 6. AI Coding Assistant Disclosure

An AI coding assistant (Antigravity / Gemini) was used to scaffold modules, author the synthetic evaluation cases, write unit/UI tests, and draft documentation. Every architectural decision—hybrid deterministic/LLM separation, FSM transition rules, prompt-injection delimiters & evidence-span grounding, asymmetric Hot-lead recall protection, and failure-analysis fixes—was iteratively verified via `pytest` and the 38-lead evaluation harness.
