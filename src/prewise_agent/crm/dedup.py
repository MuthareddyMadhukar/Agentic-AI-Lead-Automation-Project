"""Cross-channel identity extraction for CRM de-duplication."""

from __future__ import annotations

from prewise_agent.models import NormalizedLead


def extract_identity_keys(lead: NormalizedLead) -> list[tuple[str, str]]:
    """Return ordered canonical (identity_type, identity_value) pairs for lead matching."""
    keys: list[tuple[str, str]] = []
    if lead.email:
        keys.append(("email", lead.email.strip().lower()))
    if lead.phone:
        keys.append(("phone", lead.phone.strip()))
    if lead.instagram_handle:
        keys.append(("instagram_handle", lead.instagram_handle.strip().lower().lstrip("@")))
    if lead.channel_user_id and lead.source.value.startswith("instagram"):
        keys.append(("ig_user_id", lead.channel_user_id.strip()))
    return keys
