"""Base LLM provider interface, cost tracking, retries, and schema validation/repair."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Protocol

from pydantic import ValidationError

from prewise_agent.config import MODEL_PRICING_USD_PER_1K
from prewise_agent.llm.prompts import PromptVersion, build_extraction_messages, build_repair_prompt
from prewise_agent.models import ExtractedQualification, NormalizedLead


class ExtractionPipelineError(RuntimeError):
    """Raised when LLM extraction fails after configured retries and repair attempts."""


@dataclass
class LLMResponse:
    """Raw completion response with telemetry."""

    raw_text: str
    model_name: str
    tokens_in: int = 0
    tokens_out: int = 0
    latency_ms: float = 0.0
    estimated_cost_usd: float = 0.0


class LLMProvider(Protocol):
    """Protocol implemented by all LLM adapters."""

    name: str
    model_name: str

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        ...


def estimate_cost_usd(model_name: str, tokens_in: int, tokens_out: int) -> float:
    """Estimate USD cost using configured per-1K token pricing."""
    pricing = MODEL_PRICING_USD_PER_1K.get(model_name)
    if not pricing:
        for key, val in MODEL_PRICING_USD_PER_1K.items():
            if key in model_name:
                pricing = val
                break
    if not pricing:
        return 0.0
    return round(
        (tokens_in / 1000.0) * pricing["input"] + (tokens_out / 1000.0) * pricing["output"],
        6,
    )


def strip_and_extract_json(raw_text: str) -> str:
    """Clean markdown code fences and isolate the outermost JSON object."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    first = text.find("{")
    last = text.rfind("}")
    if first != -1 and last != -1 and last > first:
        return text[first : last + 1]
    return text


def heuristic_json_repair(raw_text: str) -> str:
    """Apply lightweight deterministic JSON repairs (trailing commas, smart quotes)."""
    cleaned = strip_and_extract_json(raw_text)
    cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"').replace("\u2019", "'")
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned


class StructuredExtractor:
    """Schema-validated LLM extraction with exponential-backoff retry and repair loop."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        max_retries: int = 2,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.provider = provider
        self.max_retries = max_retries
        self.timeout_seconds = timeout_seconds

    def extract(
        self,
        lead: NormalizedLead,
        *,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> tuple[ExtractedQualification, dict[str, object]]:
        """Extract and validate ExtractedQualification, retrying and repairing on errors."""
        system_prompt, user_prompt = build_extraction_messages(lead, prompt_version=prompt_version)

        total_tokens_in = 0
        total_tokens_out = 0
        total_cost = 0.0
        repair_attempts = 0
        last_error: Exception | None = None
        start_time = time.perf_counter()

        # Phase 1: Initial call with transient/timeout retries
        response: LLMResponse | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = self.provider.complete(
                    system_prompt,
                    user_prompt,
                    timeout_seconds=self.timeout_seconds,
                    lead=lead,
                    prompt_version=prompt_version,
                )
                total_tokens_in += response.tokens_in
                total_tokens_out += response.tokens_out
                total_cost += response.estimated_cost_usd
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(min(0.05 * (2**attempt), 0.5))
                else:
                    raise ExtractionPipelineError(
                        f"LLM call failed after {self.max_retries + 1} attempts: {exc}"
                    ) from exc

        assert response is not None
        candidate_text = response.raw_text

        # Phase 2: Schema validation + repair loop on malformed output
        for repair_idx in range(self.max_retries + 1):
            cleaned_json = heuristic_json_repair(candidate_text)
            try:
                parsed = json.loads(cleaned_json)
                validated = ExtractedQualification.model_validate(parsed)
                total_latency = round((time.perf_counter() - start_time) * 1000, 2)
                return validated, {
                    "model_name": response.model_name,
                    "tokens_in": total_tokens_in,
                    "tokens_out": total_tokens_out,
                    "estimated_cost_usd": round(total_cost, 6),
                    "latency_ms": total_latency,
                    "repair_attempts": repair_attempts,
                }
            except (json.JSONDecodeError, ValidationError) as err:
                last_error = err
                if repair_idx >= self.max_retries:
                    break
                repair_attempts += 1
                rep_sys, rep_usr = build_repair_prompt(candidate_text, str(err))
                try:
                    rep_resp = self.provider.complete(
                        rep_sys,
                        rep_usr,
                        timeout_seconds=self.timeout_seconds,
                        lead=lead,
                        prompt_version=prompt_version,
                    )
                    total_tokens_in += rep_resp.tokens_in
                    total_tokens_out += rep_resp.tokens_out
                    total_cost += rep_resp.estimated_cost_usd
                    candidate_text = rep_resp.raw_text
                except Exception as exc:  # noqa: BLE001
                    last_error = exc
                    break

        raise ExtractionPipelineError(
            f"Malformed LLM output could not be repaired after {repair_attempts} attempts: {last_error}"
        )
