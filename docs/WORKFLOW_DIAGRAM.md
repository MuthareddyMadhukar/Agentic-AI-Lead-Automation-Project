# Workflow Architecture & State Machine Diagrams

## 1. End-to-End Agentic Lead Pipeline (Including Guardrails, Dedup & Failure Paths)

```mermaid
flowchart TD
    IG["Instagram Webhook<br/>(DM / Comment / Lead Form)"] --> NORM["Capture & Normalize<br/>(NormalizedLead + Idempotency Key)"]
    WEB["Website Enquiry Form"] --> NORM

    NORM --> IDEMP{"Idempotency Check<br/>(idempotency_keys)"}
    IDEMP -->|Seen Before| NOOP["Return Cached Outcome<br/>(idempotent_replay=true)"]
    IDEMP -->|New Event| DEDUP["Cross-Channel Dedup<br/>(email / phone / ig_handle)"]

    DEDUP --> PRE["Deterministic Pre-Flight Guardrails<br/>(Opt-out / Sensitive / Injection)"]
    PRE -->|Opt-Out Detected| OPTOUT["Status -> Opted-out<br/>Block All Future Outreach"]
    PRE -->|Sensitive / Prompt Injection| ESC["Status -> Handed Over<br/>Priority Human Escalation"]
    PRE -->|Clean| QUAL["LLM Qualification Extractor<br/>(Pydantic Schema + Retry + Repair)"]

    QUAL -->|Persistent Failure| DLQ["Dead-Letter Error Queue<br/>(error_queue) + Human Handover"]
    QUAL -->|Validated JSON| GROUND["Post-Flight Grounding Check<br/>(Verify Evidence Spans in Input)"]

    GROUND --> SCORE["Hybrid Scoring Engine<br/>(100-pt Rubric + Hot-Recall Override)"]
    SCORE --> CONF{"Confidence >= 0.60<br/>or Clear Cold?"}

    CONF -->|No: Ambiguous| ESC
    CONF -->|Yes| ROUTE{"Score Tier"}

    ROUTE -->|Hot| BOOK["Constrained Meeting Invite<br/>(Approved Google Meet / Teams Slots)"]
    ROUTE -->|Warm| WARM["Personalized Follow-up /<br/>Max 2 Clarifying Questions"]
    ROUTE -->|Cold| COLD{"Negative Signal<br/>(Student / Spam / Low Budget)?"}

    COLD -->|Yes| PARK["Status -> Parked<br/>(No Outreach)"]
    COLD -->|No: Exploratory| NURTURE["Low-Touch Nurture Message"]

    BOOK --> GATEWAY["Delivery Gateway<br/>(Rate Limit + Opt-Out Lock + Claim Guard)"]
    WARM --> GATEWAY
    NURTURE --> GATEWAY

    GATEWAY -->|Delivery Failure| DLQ
    GATEWAY -->|Sent| AUDIT["PII-Masked Audit Log & CRM Update"]
    PARK --> AUDIT
    ESC --> AUDIT
    OPTOUT --> AUDIT
```

## 2. Code-Enforced Lead Lifecycle State Machine (`LeadStateMachine`)

```mermaid
stateDiagram-v2
    [*] --> New
    New --> Qualifying
    New --> HandedOver
    New --> OptedOut

    Qualifying --> Qualifying
    Qualifying --> Scored
    Qualifying --> HandedOver
    Qualifying --> OptedOut

    Scored --> FollowUpSent
    Scored --> Nurture
    Scored --> Parked
    Scored --> HandedOver
    Scored --> OptedOut

    FollowUpSent --> Qualifying
    FollowUpSent --> FollowUpSent
    FollowUpSent --> Nurture
    FollowUpSent --> Parked
    FollowUpSent --> HandedOver
    FollowUpSent --> Closed
    FollowUpSent --> OptedOut

    Nurture --> Qualifying
    Nurture --> FollowUpSent
    Nurture --> Parked
    Nurture --> HandedOver
    Nurture --> Closed
    Nurture --> OptedOut

    Parked --> Qualifying
    Parked --> HandedOver
    Parked --> Closed
    Parked --> OptedOut

    HandedOver --> Qualifying
    HandedOver --> Closed
    HandedOver --> OptedOut

    Closed --> OptedOut
    OptedOut --> [*]
```

> [!IMPORTANT]
> State transitions are enforced strictly in Python (`src/prewise_agent/state_machine.py`). Once a lead enters `Opted-out`, **no** transition back to `Follow-up Sent` or `Nurture` exists in `VALID_TRANSITIONS`.
