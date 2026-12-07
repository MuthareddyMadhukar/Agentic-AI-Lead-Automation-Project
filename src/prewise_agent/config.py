"""Central configuration loaded from environment variables (no secrets in code)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Prewise Lead Automation Agent."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    llm_provider: Literal["auto", "gemini", "openai", "ollama", "local"] = "auto"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_model: str = "llama3.1:8b"

    prompt_version: Literal["v1_baseline", "v2_hardened"] = "v2_hardened"
    max_llm_retries: int = Field(default=2, ge=0, le=5)
    llm_timeout_seconds: float = Field(default=20.0, gt=0)

    # Scoring & routing thresholds
    hot_score_threshold: int = 68
    warm_score_threshold: int = 38
    low_confidence_threshold: float = 0.60

    # Rate limits & compliance
    max_automated_messages_per_lead: int = 3
    followup_cooldown_minutes: int = 60

    # Storage & delivery
    crm_db_path: str = "data/prewise_crm.db"
    supabase_url: str = ""
    supabase_service_role_key: str = ""

    delivery_mode: Literal["simulated", "smtp", "telegram"] = "simulated"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    webhook_shared_secret: str = "dev-prewise-secret-change-me"


# Approved consultation meeting slots & links (never invented by LLM)
APPROVED_MEETING_SLOTS: tuple[str, ...] = (
    "Tomorrow 11:00 AM IST (Google Meet)",
    "Tomorrow 4:00 PM IST (Microsoft Teams)",
    "Day after tomorrow 11:30 AM IST (Google Meet)",
)

BOOKING_BASE_URL = "https://cal.prewise.example/consultation"

# Per-1K token USD pricing estimates for cost tracking
MODEL_PRICING_USD_PER_1K: dict[str, dict[str, float]] = {
    "gemini-2.5-flash": {"input": 0.00015, "output": 0.00060},
    "gemini-2.5-pro": {"input": 0.00125, "output": 0.00500},
    "gpt-4o-mini": {"input": 0.00015, "output": 0.00060},
    "gpt-4.1-mini": {"input": 0.00040, "output": 0.00160},
    "local-rule-nlp": {"input": 0.0, "output": 0.0},
    "ollama": {"input": 0.0, "output": 0.0},
}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings()
