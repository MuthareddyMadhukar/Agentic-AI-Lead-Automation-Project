"""Multi-channel lead payload normalization (Instagram DM/Comment/Lead Form & Website Form)."""

from __future__ import annotations

import hashlib
import re
from typing import Any, Optional

from prewise_agent.models import LeadSource, NormalizedLead


def canonicalize_email(email: Optional[str]) -> Optional[str]:
    """Normalize email to lowercase trimmed format."""
    if not email:
        return None
    cleaned = email.strip().lower()
    return cleaned if "@" in cleaned and "." in cleaned.split("@")[-1] else None


def canonicalize_phone(phone: Optional[str]) -> Optional[str]:
    """Normalize phone numbers (handles +91 / 0-prefixed Indian & international numbers)."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    if not digits:
        return None
    # Strip leading 0 on 11-digit local Indian numbers -> +91XXXXXXXXXX
    if len(digits) == 11 and digits.startswith("0"):
        digits = "91" + digits[1:]
    elif len(digits) == 10:
        digits = "91" + digits
    if len(digits) < 10:
        return None
    return f"+{digits}"


def canonicalize_handle(handle: Optional[str]) -> Optional[str]:
    """Normalize Instagram username to lowercase without leading @."""
    if not handle:
        return None
    cleaned = handle.strip().lower().lstrip("@")
    return cleaned or None


def _compute_idempotency_key(
    explicit_id: Optional[str],
    source: LeadSource,
    channel_user_id: Optional[str],
    raw_message: str,
) -> str:
    """Create a deterministic idempotency key from webhook event_id or canonical payload hash."""
    if explicit_id:
        return f"{source.value}:{explicit_id}"
    digest = hashlib.sha256(
        f"{source.value}|{channel_user_id or ''}|{raw_message.strip().lower()}".encode("utf-8")
    ).hexdigest()[:24]
    return f"{source.value}:hash:{digest}"


def _extract_inline_contact(text: str) -> tuple[Optional[str], Optional[str]]:
    """Extract inline email or phone if a user typed contact info directly in a DM/comment."""
    email_match = re.search(r"\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b", text)
    phone_match = re.search(r"(?<!\d)(\+?\d[\d\s\-]{8,14}\d)(?!\d)", text)
    email = canonicalize_email(email_match.group(0)) if email_match else None
    phone = canonicalize_phone(phone_match.group(1)) if phone_match else None
    return email, phone


def normalize_lead_payload(payload: dict[str, Any]) -> NormalizedLead:
    """Normalize Instagram (DM/comment/lead form) or Website form payloads to NormalizedLead."""
    channel_hint = str(payload.get("channel") or payload.get("source") or "").lower()

    # 1. Website form shape
    if (
        "website" in channel_hint
        or "form_id" in payload
        or ("email" in payload and "message" in payload and "ig_user_id" not in payload and "entry" not in payload)
    ):
        raw_message = str(payload.get("message") or payload.get("requirements") or "").strip()
        inline_email, inline_phone = _extract_inline_contact(raw_message)
        email = canonicalize_email(payload.get("email")) or inline_email
        phone = canonicalize_phone(payload.get("phone")) or inline_phone
        ig_handle = canonicalize_handle(payload.get("instagram_handle"))
        event_id = payload.get("event_id") or payload.get("submission_id")
        return NormalizedLead(
            event_id=str(event_id) if event_id else _compute_idempotency_key(None, LeadSource.WEBSITE_FORM, email or phone, raw_message),
            idempotency_key=_compute_idempotency_key(
                str(event_id) if event_id else None,
                LeadSource.WEBSITE_FORM,
                email or phone,
                raw_message,
            ),
            source=LeadSource.WEBSITE_FORM,
            channel_user_id=email or phone,
            full_name=payload.get("name") or payload.get("full_name"),
            email=email,
            phone=phone,
            instagram_handle=ig_handle,
            company=payload.get("company"),
            location=payload.get("location") or payload.get("city"),
            raw_message=raw_message,
            no_reply_after_clarification=bool(payload.get("no_reply_after_clarification", False)),
            metadata={k: v for k, v in payload.items() if k not in {"message", "email", "phone"}},
        )

    # 2. Meta / Instagram Graph API webhook envelope OR simplified Instagram payload
    if "entry" in payload and isinstance(payload["entry"], list) and payload["entry"]:
        entry = payload["entry"][0]
        if "messaging" in entry and entry["messaging"]:
            msg_obj = entry["messaging"][0]
            sender_id = str(msg_obj.get("sender", {}).get("id") or "")
            raw_message = str(msg_obj.get("message", {}).get("text") or "").strip()
            mid = msg_obj.get("message", {}).get("mid") or entry.get("id")
            inline_email, inline_phone = _extract_inline_contact(raw_message)
            return NormalizedLead(
                event_id=str(mid or _compute_idempotency_key(None, LeadSource.INSTAGRAM_DM, sender_id, raw_message)),
                idempotency_key=_compute_idempotency_key(
                    str(mid) if mid else None,
                    LeadSource.INSTAGRAM_DM,
                    sender_id,
                    raw_message,
                ),
                source=LeadSource.INSTAGRAM_DM,
                channel_user_id=sender_id or None,
                full_name=payload.get("sender_name"),
                email=inline_email,
                phone=inline_phone,
                instagram_handle=canonicalize_handle(payload.get("username") or sender_id),
                raw_message=raw_message,
                no_reply_after_clarification=bool(payload.get("no_reply_after_clarification", False)),
                metadata={"meta_entry_id": entry.get("id")},
            )

    # 3. Simplified Instagram DM / Comment / Lead Ad Form
    if "comment" in channel_hint or "comment_text" in payload:
        source = LeadSource.INSTAGRAM_COMMENT
    elif "lead_form" in channel_hint or "leadgen_id" in payload or "field_data" in payload:
        source = LeadSource.INSTAGRAM_LEAD_FORM
    else:
        source = LeadSource.INSTAGRAM_DM

    # Flatten Meta Lead Ad field_data if present
    field_map: dict[str, str] = {}
    for item in payload.get("field_data", []) or []:
        if isinstance(item, dict) and item.get("name") and item.get("values"):
            field_map[str(item["name"]).lower()] = str(item["values"][0])

    raw_message = str(
        payload.get("message")
        or payload.get("text")
        or payload.get("comment_text")
        or field_map.get("project_details")
        or field_map.get("requirements")
        or ""
    ).strip()

    inline_email, inline_phone = _extract_inline_contact(raw_message)
    email = canonicalize_email(payload.get("email") or field_map.get("email")) or inline_email
    phone = canonicalize_phone(payload.get("phone") or field_map.get("phone_number")) or inline_phone
    ig_handle = canonicalize_handle(
        payload.get("instagram_handle") or payload.get("username") or payload.get("handle")
    )
    sender_id = str(payload.get("ig_user_id") or payload.get("sender_id") or ig_handle or "")
    event_id = payload.get("event_id") or payload.get("message_id") or payload.get("leadgen_id")

    return NormalizedLead(
        event_id=str(event_id) if event_id else _compute_idempotency_key(None, source, sender_id, raw_message),
        idempotency_key=_compute_idempotency_key(
            str(event_id) if event_id else None,
            source,
            sender_id,
            raw_message,
        ),
        source=source,
        channel_user_id=sender_id or None,
        full_name=payload.get("name") or payload.get("full_name") or field_map.get("full_name"),
        email=email,
        phone=phone,
        instagram_handle=ig_handle,
        company=payload.get("company") or field_map.get("company_name"),
        location=payload.get("location") or payload.get("city") or field_map.get("city"),
        raw_message=raw_message,
        no_reply_after_clarification=bool(payload.get("no_reply_after_clarification", False)),
        metadata={k: v for k, v in payload.items() if k not in {"message", "text", "email", "phone"}},
    )
