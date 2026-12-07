"""Rate-limited, opt-out-safe, anti-hallucination outbound delivery gateway."""

from __future__ import annotations

import smtplib
import time
from dataclasses import dataclass
from datetime import timedelta
from email.message import EmailMessage
from typing import Optional

import httpx

from prewise_agent.config import Settings
from prewise_agent.crm.repository import SQLiteCRMRepository
from prewise_agent.guardrails import mask_email, mask_phone, validate_outbound_message
from prewise_agent.models import LeadRecord, utc_now


class DeliveryBlockedError(RuntimeError):
    """Raised when compliance rules (opt-out, rate limit, or unapproved claim) block sending."""


class DeliveryTransientError(RuntimeError):
    """Raised when an external delivery transport fails transiently."""


@dataclass
class DeliveryReceipt:
    sent: bool
    status: str
    reason: str
    masked_recipient: Optional[str] = None


class DeliveryGateway:
    """Delivers approved follow-ups via simulated log, SMTP, or Telegram with compliance locks."""

    def __init__(self, crm: SQLiteCRMRepository, settings: Settings) -> None:
        self.crm = crm
        self.settings = settings

    def send_message(
        self,
        lead: LeadRecord,
        message_body: str,
        *,
        subject: str = "Prewise — Following up on your enquiry",
        bypass_cooldown: bool = False,
    ) -> DeliveryReceipt:
        """Check opt-out, rate limit, cooldown, and outbound claim rules before sending."""
        if lead.opted_out:
            return DeliveryReceipt(
                sent=False,
                status="blocked_opted_out",
                reason="Compliance lock: lead is marked Opted-out.",
            )

        if lead.automated_messages_sent >= self.settings.max_automated_messages_per_lead:
            return DeliveryReceipt(
                sent=False,
                status="blocked_rate_limit",
                reason=(
                    f"Rate limit reached ({lead.automated_messages_sent}/"
                    f"{self.settings.max_automated_messages_per_lead} messages)."
                ),
            )

        if not bypass_cooldown and lead.last_contacted_at is not None:
            cooldown = timedelta(minutes=self.settings.followup_cooldown_minutes)
            if utc_now() - lead.last_contacted_at < cooldown:
                return DeliveryReceipt(
                    sent=False,
                    status="blocked_cooldown",
                    reason=f"Cooldown active ({self.settings.followup_cooldown_minutes} min).",
                )

        is_safe, violations = validate_outbound_message(message_body)
        if not is_safe:
            raise DeliveryBlockedError(f"Outbound content rejected by guardrail: {violations}")

        recipient = (
            lead.contact_details.get("email")
            or lead.contact_details.get("phone")
            or lead.contact_details.get("instagram_handle")
        )
        masked_recipient = (
            mask_email(lead.contact_details.get("email"))
            or mask_phone(lead.contact_details.get("phone"))
            or lead.contact_details.get("instagram_handle")
        )

        # Retry transient delivery errors up to 2 times
        mode = self.settings.delivery_mode
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                if mode == "smtp" and lead.contact_details.get("email") and self.settings.smtp_host:
                    self._send_smtp(lead.contact_details["email"], subject, message_body)  # type: ignore[arg-type]
                elif mode == "telegram" and self.settings.telegram_bot_token and self.settings.telegram_chat_id:
                    self._send_telegram(message_body)
                self.crm.log_outbound_message(
                    lead_id=lead.id,
                    channel=lead.primary_source.value,
                    recipient=masked_recipient,
                    message_body=message_body,
                    delivery_mode=mode,
                    status="sent",
                )
                return DeliveryReceipt(
                    sent=True,
                    status="sent",
                    reason=f"Delivered via {mode}",
                    masked_recipient=masked_recipient,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt < 2:
                    time.sleep(0.05 * (2**attempt))

        self.crm.log_outbound_message(
            lead_id=lead.id,
            channel=lead.primary_source.value,
            recipient=masked_recipient,
            message_body=message_body,
            delivery_mode=mode,
            status=f"failed:{last_err}",
        )
        raise DeliveryTransientError(f"Delivery failed after retries: {last_err}")

    def _send_smtp(self, to_email: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.settings.smtp_user or "noreply@prewise.example"
        msg["To"] = to_email
        msg.set_content(body)
        with smtplib.SMTP(self.settings.smtp_host, self.settings.smtp_port, timeout=10) as server:
            server.starttls()
            if self.settings.smtp_user and self.settings.smtp_password:
                server.login(self.settings.smtp_user, self.settings.smtp_password)
            server.send_message(msg)

    def _send_telegram(self, body: str) -> None:
        url = f"https://api.telegram.org/bot{self.settings.telegram_bot_token}/sendMessage"
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                url,
                json={"chat_id": self.settings.telegram_chat_id, "text": body},
            )
            resp.raise_for_status()
