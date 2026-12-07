"""SQLite CRM repository with deduplication, idempotency, audit logs, DLQ, and feedback loop."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from prewise_agent.crm.dedup import extract_identity_keys
from prewise_agent.models import (
    ActivityEvent,
    AuditLogEntry,
    DeadLetterItem,
    FeedbackEvent,
    LeadRecord,
    LeadScoreTier,
    LeadSource,
    LeadStatus,
    NormalizedLead,
    WorkflowOutcome,
    utc_now,
)


class CRMStorageError(RuntimeError):
    """Raised when CRM persistence fails after retries."""


class SQLiteCRMRepository:
    """Thread-safe SQLite CRM store mirroring our production Supabase Postgres schema."""

    def __init__(self, db_path: str = "data/prewise_crm.db") -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _run_with_retry(self, fn: Any, retries: int = 2) -> Any:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                return fn()
            except sqlite3.OperationalError as exc:
                last_exc = exc
                if attempt < retries:
                    time.sleep(0.05 * (2**attempt))
                else:
                    raise CRMStorageError(f"CRM write failed after retries: {exc}") from exc
        raise CRMStorageError(str(last_exc))

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    id TEXT PRIMARY KEY,
                    primary_source TEXT NOT NULL,
                    sources_seen_json TEXT NOT NULL,
                    contact_details_json TEXT NOT NULL,
                    extracted_fields_json TEXT,
                    score TEXT,
                    reason TEXT,
                    confidence REAL,
                    status TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    automated_messages_sent INTEGER NOT NULL DEFAULT 0,
                    opted_out INTEGER NOT NULL DEFAULT 0,
                    last_contacted_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    activity_history_json TEXT NOT NULL,
                    last_message_sent TEXT,
                    handover_reason TEXT
                );

                CREATE TABLE IF NOT EXISTS lead_identities (
                    identity_type TEXT NOT NULL,
                    identity_value TEXT NOT NULL,
                    lead_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (identity_type, identity_value),
                    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS idempotency_keys (
                    idempotency_key TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL,
                    outcome_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_logs (
                    audit_id TEXT PRIMARY KEY,
                    lead_id TEXT,
                    event_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    masked_input TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    model_output_json TEXT NOT NULL,
                    decision_json TEXT NOT NULL,
                    action_taken TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    tokens_in INTEGER NOT NULL,
                    tokens_out INTEGER NOT NULL,
                    estimated_cost_usd REAL NOT NULL,
                    repair_attempts INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS outbound_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id TEXT NOT NULL,
                    channel TEXT NOT NULL,
                    recipient TEXT,
                    message_body TEXT NOT NULL,
                    delivery_mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS error_queue (
                    dlq_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    error_message TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    resolved INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS feedback_events (
                    feedback_id TEXT PRIMARY KEY,
                    lead_id TEXT NOT NULL,
                    predicted_tier TEXT,
                    actual_outcome TEXT NOT NULL,
                    human_notes TEXT,
                    reviewer TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _row_to_lead(row: sqlite3.Row) -> LeadRecord:
        extracted_raw = row["extracted_fields_json"]
        from prewise_agent.models import ExtractedQualification

        return LeadRecord(
            id=row["id"],
            primary_source=LeadSource(row["primary_source"]),
            sources_seen=[LeadSource(s) for s in json.loads(row["sources_seen_json"])],
            contact_details=json.loads(row["contact_details_json"]),
            extracted_fields=(
                ExtractedQualification.model_validate_json(extracted_raw)
                if extracted_raw
                else None
            ),
            score=LeadScoreTier(row["score"]) if row["score"] else None,
            reason=row["reason"],
            confidence=row["confidence"],
            status=LeadStatus(row["status"]),
            owner=row["owner"],
            automated_messages_sent=row["automated_messages_sent"],
            opted_out=bool(row["opted_out"]),
            last_contacted_at=row["last_contacted_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            activity_history=[
                ActivityEvent.model_validate(item)
                for item in json.loads(row["activity_history_json"])
            ],
            last_message_sent=row["last_message_sent"],
            handover_reason=row["handover_reason"],
        )

    def get_idempotent_outcome(self, idempotency_key: str) -> Optional[WorkflowOutcome]:
        """Return previously persisted outcome if this webhook event was already processed."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT outcome_json FROM idempotency_keys WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if not row:
                return None
            outcome = WorkflowOutcome.model_validate_json(row["outcome_json"])
            outcome.idempotent_replay = True
            return outcome

    def save_idempotent_outcome(self, idempotency_key: str, outcome: WorkflowOutcome) -> None:
        """Persist idempotency key alongside its outcome."""
        def _op() -> None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO idempotency_keys (idempotency_key, lead_id, outcome_json, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        idempotency_key,
                        outcome.lead_id,
                        outcome.model_dump_json(),
                        utc_now().isoformat(),
                    ),
                )

        self._run_with_retry(_op)

    def find_existing_lead(self, normalized: NormalizedLead) -> Optional[LeadRecord]:
        """Find existing lead across any known identity key (email, phone, ig_handle, ig_user_id)."""
        keys = extract_identity_keys(normalized)
        if not keys:
            return None
        with self._connect() as conn:
            for id_type, id_val in keys:
                row = conn.execute(
                    """
                    SELECT l.* FROM leads l
                    JOIN lead_identities li ON li.lead_id = l.id
                    WHERE li.identity_type = ? AND li.identity_value = ?
                    LIMIT 1
                    """,
                    (id_type, id_val),
                ).fetchone()
                if row:
                    return self._row_to_lead(row)
        return None

    def get_lead(self, lead_id: str) -> Optional[LeadRecord]:
        """Fetch a single lead by ID."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            return self._row_to_lead(row) if row else None

    def list_leads(self, limit: int = 200) -> list[LeadRecord]:
        """List leads ordered by most recently updated."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM leads ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._row_to_lead(r) for r in rows]

    def upsert_lead(self, lead: LeadRecord, normalized: Optional[NormalizedLead] = None) -> LeadRecord:
        """Insert or update a lead and register all known identity keys."""
        lead.updated_at = utc_now()

        def _op() -> None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO leads (
                        id, primary_source, sources_seen_json, contact_details_json,
                        extracted_fields_json, score, reason, confidence, status, owner,
                        automated_messages_sent, opted_out, last_contacted_at,
                        created_at, updated_at, activity_history_json, last_message_sent, handover_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        sources_seen_json = excluded.sources_seen_json,
                        contact_details_json = excluded.contact_details_json,
                        extracted_fields_json = excluded.extracted_fields_json,
                        score = excluded.score,
                        reason = excluded.reason,
                        confidence = excluded.confidence,
                        status = excluded.status,
                        owner = excluded.owner,
                        automated_messages_sent = excluded.automated_messages_sent,
                        opted_out = excluded.opted_out,
                        last_contacted_at = excluded.last_contacted_at,
                        updated_at = excluded.updated_at,
                        activity_history_json = excluded.activity_history_json,
                        last_message_sent = excluded.last_message_sent,
                        handover_reason = excluded.handover_reason
                    """,
                    (
                        lead.id,
                        lead.primary_source.value,
                        json.dumps([s.value for s in lead.sources_seen]),
                        json.dumps(lead.contact_details),
                        lead.extracted_fields.model_dump_json() if lead.extracted_fields else None,
                        lead.score.value if lead.score else None,
                        lead.reason,
                        lead.confidence,
                        lead.status.value,
                        lead.owner,
                        lead.automated_messages_sent,
                        int(lead.opted_out),
                        lead.last_contacted_at.isoformat() if lead.last_contacted_at else None,
                        lead.created_at.isoformat(),
                        lead.updated_at.isoformat(),
                        json.dumps([a.model_dump(mode="json") for a in lead.activity_history]),
                        lead.last_message_sent,
                        lead.handover_reason,
                    ),
                )
                if normalized is not None:
                    for id_type, id_val in extract_identity_keys(normalized):
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO lead_identities (identity_type, identity_value, lead_id, created_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (id_type, id_val, lead.id, utc_now().isoformat()),
                        )

        self._run_with_retry(_op)
        return lead

    def add_audit_log(self, entry: AuditLogEntry) -> None:
        """Persist an immutable audit log record."""
        def _op() -> None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO audit_logs (
                        audit_id, lead_id, event_id, timestamp, masked_input, model_name,
                        prompt_version, model_output_json, decision_json, action_taken,
                        latency_ms, tokens_in, tokens_out, estimated_cost_usd, repair_attempts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.audit_id,
                        entry.lead_id,
                        entry.event_id,
                        entry.timestamp.isoformat(),
                        entry.masked_input,
                        entry.model_name,
                        entry.prompt_version,
                        json.dumps(entry.model_output),
                        json.dumps(entry.decision),
                        entry.action_taken,
                        entry.latency_ms,
                        entry.tokens_in,
                        entry.tokens_out,
                        entry.estimated_cost_usd,
                        entry.repair_attempts,
                    ),
                )

        self._run_with_retry(_op)

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return recent audit logs for observability inspection."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def log_outbound_message(
        self,
        *,
        lead_id: str,
        channel: str,
        recipient: Optional[str],
        message_body: str,
        delivery_mode: str,
        status: str,
    ) -> None:
        """Record an outbound follow-up or meeting-booking message."""
        def _op() -> None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO outbound_messages (
                        lead_id, channel, recipient, message_body, delivery_mode, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (lead_id, channel, recipient, message_body, delivery_mode, status, utc_now().isoformat()),
                )

        self._run_with_retry(_op)

    def list_outbound_messages(self, lead_id: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        """List logged outbound messages."""
        with self._connect() as conn:
            if lead_id:
                rows = conn.execute(
                    "SELECT * FROM outbound_messages WHERE lead_id = ? ORDER BY id DESC LIMIT ?",
                    (lead_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM outbound_messages ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    def enqueue_dlq(self, item: DeadLetterItem) -> None:
        """Push a failed event into the persistent Dead Letter Queue."""
        def _op() -> None:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO error_queue (
                        dlq_id, event_id, stage, error_message, payload_json, retry_count, resolved, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.dlq_id,
                        item.event_id,
                        item.stage,
                        item.error_message,
                        json.dumps(item.payload),
                        item.retry_count,
                        int(item.resolved),
                        item.created_at.isoformat(),
                    ),
                )

        self._run_with_retry(_op)

    def list_dlq(self, include_resolved: bool = False) -> list[DeadLetterItem]:
        """List Dead Letter Queue items."""
        with self._connect() as conn:
            query = (
                "SELECT * FROM error_queue ORDER BY created_at DESC"
                if include_resolved
                else "SELECT * FROM error_queue WHERE resolved = 0 ORDER BY created_at DESC"
            )
            rows = conn.execute(query).fetchall()
            return [
                DeadLetterItem(
                    dlq_id=r["dlq_id"],
                    event_id=r["event_id"],
                    stage=r["stage"],
                    error_message=r["error_message"],
                    payload=json.loads(r["payload_json"]),
                    retry_count=r["retry_count"],
                    resolved=bool(r["resolved"]),
                    created_at=r["created_at"],
                )
                for r in rows
            ]

    def mark_dlq_resolved(self, dlq_id: str, increment_retry: bool = False) -> None:
        """Mark a DLQ item as resolved (or bump retry count)."""
        with self._connect() as conn:
            if increment_retry:
                conn.execute(
                    "UPDATE error_queue SET retry_count = retry_count + 1 WHERE dlq_id = ?",
                    (dlq_id,),
                )
            else:
                conn.execute(
                    "UPDATE error_queue SET resolved = 1 WHERE dlq_id = ?", (dlq_id,)
                )

    def add_feedback(self, event: FeedbackEvent) -> None:
        """Store human sales outcome feedback to track model calibration."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO feedback_events (
                    feedback_id, lead_id, predicted_tier, actual_outcome, human_notes, reviewer, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.feedback_id,
                    event.lead_id,
                    event.predicted_tier.value if event.predicted_tier else None,
                    event.actual_outcome,
                    event.human_notes,
                    event.reviewer,
                    event.created_at.isoformat(),
                ),
            )

    def list_feedback(self, limit: int = 100) -> list[dict[str, Any]]:
        """List human outcome feedback records."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM feedback_events ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]
