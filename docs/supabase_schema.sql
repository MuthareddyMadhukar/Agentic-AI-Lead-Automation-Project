-- Production Supabase (PostgreSQL) schema mirroring local SQLite CRM

create table if not exists public.leads (
    id text primary key,
    primary_source text not null,
    sources_seen_json jsonb not null default '[]'::jsonb,
    contact_details_json jsonb not null default '{}'::jsonb,
    extracted_fields_json jsonb,
    score text check (score in ('Hot', 'Warm', 'Cold')),
    reason text,
    confidence double precision,
    status text not null,
    owner text not null default 'ai-agent',
    automated_messages_sent integer not null default 0,
    opted_out boolean not null default false,
    last_contacted_at timestamptz,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now(),
    activity_history_json jsonb not null default '[]'::jsonb,
    last_message_sent text,
    handover_reason text
);

create table if not exists public.lead_identities (
    identity_type text not null,
    identity_value text not null,
    lead_id text not null references public.leads(id) on delete cascade,
    created_at timestamptz not null default now(),
    primary key (identity_type, identity_value)
);

create table if not exists public.idempotency_keys (
    idempotency_key text primary key,
    lead_id text not null,
    outcome_json jsonb not null,
    created_at timestamptz not null default now()
);

create table if not exists public.audit_logs (
    audit_id text primary key,
    lead_id text,
    event_id text not null,
    timestamp timestamptz not null default now(),
    masked_input text not null,
    model_name text not null,
    prompt_version text not null,
    model_output_json jsonb not null default '{}'::jsonb,
    decision_json jsonb not null default '{}'::jsonb,
    action_taken text not null,
    latency_ms double precision not null default 0,
    tokens_in integer not null default 0,
    tokens_out integer not null default 0,
    estimated_cost_usd double precision not null default 0,
    repair_attempts integer not null default 0
);

create table if not exists public.outbound_messages (
    id bigint generated always as identity primary key,
    lead_id text not null references public.leads(id) on delete cascade,
    channel text not null,
    recipient text,
    message_body text not null,
    delivery_mode text not null,
    status text not null,
    created_at timestamptz not null default now()
);

create table if not exists public.error_queue (
    dlq_id text primary key,
    event_id text not null,
    stage text not null,
    error_message text not null,
    payload_json jsonb not null,
    retry_count integer not null default 0,
    resolved boolean not null default false,
    created_at timestamptz not null default now()
);

create table if not exists public.feedback_events (
    feedback_id text primary key,
    lead_id text not null references public.leads(id) on delete cascade,
    predicted_tier text,
    actual_outcome text not null,
    human_notes text,
    reviewer text not null,
    created_at timestamptz not null default now()
);

create index if not exists idx_leads_status on public.leads(status);
create index if not exists idx_leads_score on public.leads(score);
create index if not exists idx_audit_logs_lead_id on public.audit_logs(lead_id);
