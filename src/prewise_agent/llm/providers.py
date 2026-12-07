"""Concrete LLM provider implementations (Gemini, OpenAI/Ollama, and Local NLP Baseline)."""

from __future__ import annotations

import json
import re
import time
from typing import Optional

import httpx

from prewise_agent.config import Settings
from prewise_agent.llm.base import LLMProvider, LLMResponse, estimate_cost_usd
from prewise_agent.llm.prompts import PromptVersion
from prewise_agent.models import ExtractedQualification, NormalizedLead


class GeminiProvider:
    """Google Gemini REST API provider with JSON mode."""

    name = "gemini"

    def __init__(self, api_key: str, model_name: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key
        self.model_name = model_name

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        start = time.perf_counter()
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent?key={self.api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        usage = data.get("usageMetadata", {})
        tokens_in = int(usage.get("promptTokenCount", 0))
        tokens_out = int(usage.get("candidatesTokenCount", 0))
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return LLMResponse(
            raw_text=raw_text,
            model_name=self.model_name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
            estimated_cost_usd=estimate_cost_usd(self.model_name, tokens_in, tokens_out),
        )


class OpenAICompatibleProvider:
    """OpenAI / OpenRouter / Groq / Ollama ChatCompletions provider with JSON mode."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model_name: str,
        provider_name: str = "openai",
    ) -> None:
        self.api_key = api_key or "ollama"
        self.base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.name = provider_name

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        start = time.perf_counter()
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        payload = {
            "model": self.model_name,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        raw_text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        tokens_in = int(usage.get("prompt_tokens", 0))
        tokens_out = int(usage.get("completion_tokens", 0))
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return LLMResponse(
            raw_text=raw_text,
            model_name=self.model_name,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=latency_ms,
            estimated_cost_usd=estimate_cost_usd(self.model_name, tokens_in, tokens_out),
        )


class LocalRuleNLPProvider:
    """Deterministic zero-cost bilingual (EN/Hinglish) NLP extractor for offline execution & CI.

    Faithfully reflects differences between v1_baseline (naive zero-shot) and v2_hardened
    (Hinglish/Indian-currency aware, indirect-authority aware, evidence-span grounded).
    """

    name = "local"
    model_name = "local-rule-nlp"

    _TECH_NEEDS = re.compile(
        r"\b(website|web app|mobile app|android|ios|flutter|react|crm|erp|shopify|ecommerce|"
        r"e-commerce|ai chatbot|automation|workflow|dashboard|saas|portal|api|integration|"
        r"lead automation|booking system|cloud migration|mvp|software|digital transformation)\b",
        re.IGNORECASE,
    )
    _URGENT_EN = re.compile(
        r"\b(urgent|asap|immediately|this week|next week|within \d+ (days?|weeks?)|"
        r"by friday|by monday|q1 launch|launch soon|go live soon|right away|on priority)\b",
        re.IGNORECASE,
    )
    _URGENT_HINGLISH = re.compile(
        r"\b(jaldi|turant|abhi|iss hafte|agle hafte|fatafat|kal tak|ekdum urgent)\b",
        re.IGNORECASE,
    )
    _NEAR_TERM = re.compile(
        r"\b(this month|next month|within 1-2 months|in 4-6 weeks|upcoming quarter|soon|planning to start)\b",
        re.IGNORECASE,
    )
    _EXPLORATORY = re.compile(
        r"\b(no rush|sometime later|just exploring|next year|maybe later|later this year|future)\b",
        re.IGNORECASE,
    )
    _BUDGET_HIGH_EN = re.compile(
        r"(?:\$|usd\s*)([5-9]\d{3}|\d{2,3},?\d{3}|\d+\s*k)\b|"
        r"(?:₹|rs\.?|inr)\s*([3-9]\s*(?:l|lac|lakh|lakhs)|[1-9]\d\s*(?:l|lac|lakh|lakhs)|[1-9]\s*cr)\b|"
        r"\b([3-9]\s*(?:l|lac|lakh|lakhs)|[1-9]\d\s*(?:l|lac|lakh|lakhs))\b",
        re.IGNORECASE,
    )
    _BUDGET_MID_EN = re.compile(
        r"(?:\$|usd\s*)([1-4],?\d{3}|[1-4]k)\b|"
        r"(?:₹|rs\.?|inr)\s*([12]\s*(?:l|lac|lakh|lakhs)|[5-9]\d\s*k|\d{5,6})\b|"
        r"\b([12]\s*(?:l|lac|lakh|lakhs)|[5-9]\d\s*k|budget (?:is |around |approved|ready))\b",
        re.IGNORECASE,
    )
    _BUDGET_LOW_EN = re.compile(
        r"(?:\$|usd\s*)(\d{2,3})\b|(?:₹|rs\.?|inr)\s*([1-9]\d{2,3}|[1-3]\d\s*k)\b|"
        r"\b(tight budget|low budget|cheap|under 20k|under ₹20|5000 rs|10k max|minimal budget|free)\b",
        re.IGNORECASE,
    )
    _AUTHORITY_EXPLICIT = re.compile(
        r"\b(founder|co-founder|cofounder|ceo|cto|coo|director|owner|vp |head of|"
        r"managing partner|decision maker|i approve|my company|our agency|our clinic|i run)\b",
        re.IGNORECASE,
    )
    _NEGATIVE_COLD = re.compile(
        r"\b(student|college project|final year project|internship|looking for a job|hiring me|"
        r"just browsing|just checking|timepass|free template|homework|assignment|"
        r"seo backlinks|buy followers|crypto signal|betting|casino)\b",
        re.IGNORECASE,
    )
    _HINGLISH_MARKERS = re.compile(
        r"\b(chahiye|karna hai|karwana|banwana|kitna|batao|bhejo|jaldi|haatho haath|humara|hamara|paisa|kharcha|bhai|sir ji)\b",
        re.IGNORECASE,
    )

    def complete(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        timeout_seconds: float = 20.0,
        lead: NormalizedLead | None = None,
        prompt_version: PromptVersion = "v2_hardened",
    ) -> LLMResponse:
        start = time.perf_counter()

        # Support JSON repair requests deterministically if invoked during tests
        if "strict JSON repair utility" in system_prompt:
            repaired = self._repair_json_from_prompt(user_prompt)
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            return LLMResponse(
                raw_text=repaired,
                model_name=f"{self.model_name}:{prompt_version}",
                tokens_in=len(user_prompt) // 4,
                tokens_out=len(repaired) // 4,
                latency_ms=latency_ms,
                estimated_cost_usd=0.0,
            )

        text = lead.raw_message if lead else user_prompt
        extracted = self._extract_for_text(text, lead=lead, prompt_version=prompt_version)
        raw_json = extracted.model_dump_json()
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return LLMResponse(
            raw_text=raw_json,
            model_name=f"{self.model_name}:{prompt_version}",
            tokens_in=max(40, len(user_prompt) // 4),
            tokens_out=max(40, len(raw_json) // 4),
            latency_ms=latency_ms,
            estimated_cost_usd=0.0,
        )

    @staticmethod
    def _repair_json_from_prompt(user_prompt: str) -> str:
        match = re.search(r"Malformed output:\s*(.*?)\s*Target JSON Schema:", user_prompt, re.DOTALL)
        if match:
            snippet = match.group(1).strip()
            first, last = snippet.find("{"), snippet.rfind("}")
            if first != -1 and last != -1:
                try:
                    data = json.loads(snippet[first : last + 1])
                    return ExtractedQualification.model_validate(data).model_dump_json()
                except Exception:  # noqa: BLE001
                    pass
        return ExtractedQualification(
            need_summary="Unparsed inquiry requiring review",
            need_clarity="vague",
            llm_confidence=0.45,
            llm_reason="Repaired fallback extraction.",
        ).model_dump_json()

    def _extract_for_text(
        self,
        text: str,
        *,
        lead: Optional[NormalizedLead],
        prompt_version: PromptVersion,
    ) -> ExtractedQualification:
        lower = text.lower()
        evidence: dict[str, str] = {}
        intent_signals: list[str] = []
        negative_signals: list[str] = []

        # Language detection
        language: str = "en"
        if self._HINGLISH_MARKERS.search(text):
            language = "hinglish"

        # Negative / Cold signals
        neg_matches = self._NEGATIVE_COLD.findall(text)
        if neg_matches:
            negative_signals.extend(sorted({m.lower() for m in neg_matches}))

        # Need extraction
        need_matches = self._TECH_NEEDS.findall(text)
        need_summary: Optional[str] = None
        need_clarity = "none"
        if negative_signals and any(
            x in negative_signals for x in ("seo backlinks", "buy followers", "crypto signal", "betting", "casino")
        ):
            need_clarity = "out_of_scope"
            need_summary = "Out-of-scope / spam inquiry"
        elif need_matches:
            unique_needs = list(dict.fromkeys(m.lower() for m in need_matches))
            need_summary = ", ".join(unique_needs[:3])
            word_count = len(text.split())
            need_clarity = "clear" if (len(unique_needs) >= 2 or word_count >= 14) else "moderate"
            first_match = self._TECH_NEEDS.search(text)
            if first_match:
                evidence["need"] = first_match.group(0)
            intent_signals.append(f"need:{need_summary}")
        elif len(text.split()) >= 8 and not negative_signals:
            need_summary = text[:80].strip()
            need_clarity = "vague"
        elif len(text.strip()) > 0:
            need_clarity = "vague" if not negative_signals else "out_of_scope"

        # Budget extraction (v1 misses Indian shorthand like "lac" without currency symbol)
        budget_text: Optional[str] = None
        budget_tier = "unspecified"
        if prompt_version == "v1_baseline":
            m_high = re.search(r"(\$\s*[5-9]\d{3}|\$\s*\d{2,3},?\d{3}|₹\s*[3-9]\s*lakh)", text, re.IGNORECASE)
            m_mid = re.search(r"(\$\s*[1-4],?\d{3}|₹\s*[12]\s*lakh)", text, re.IGNORECASE)
            m_low = re.search(r"\b(low budget|tight budget|free)\b", text, re.IGNORECASE)
        else:
            m_high = self._BUDGET_HIGH_EN.search(text)
            m_mid = self._BUDGET_MID_EN.search(text)
            m_low = self._BUDGET_LOW_EN.search(text)

        if m_high:
            budget_tier = "explicit_high"
            budget_text = m_high.group(0).strip()
            evidence["budget"] = budget_text
            intent_signals.append(f"budget:{budget_text}")
        elif m_mid:
            budget_tier = "explicit_mid"
            budget_text = m_mid.group(0).strip()
            evidence["budget"] = budget_text
            intent_signals.append(f"budget:{budget_text}")
        elif m_low:
            budget_tier = "explicit_low"
            budget_text = m_low.group(0).strip()
            evidence["budget"] = budget_text
            negative_signals.append("low_budget")

        # Timeline extraction (v2 understands Hinglish urgency)
        timeline_text: Optional[str] = None
        timeline_urgency = "unspecified"
        urg_match = self._URGENT_EN.search(text) or (
            self._URGENT_HINGLISH.search(text) if prompt_version == "v2_hardened" else None
        )
        near_match = self._NEAR_TERM.search(text)
        exp_match = self._EXPLORATORY.search(text)

        if urg_match:
            timeline_urgency = "urgent"
            timeline_text = urg_match.group(0).strip()
            evidence["timeline"] = timeline_text
            intent_signals.append(f"timeline:{timeline_text}")
        elif near_match:
            timeline_urgency = "near_term"
            timeline_text = near_match.group(0).strip()
            evidence["timeline"] = timeline_text
            intent_signals.append(f"timeline:{timeline_text}")
        elif exp_match:
            timeline_urgency = "exploratory"
            timeline_text = exp_match.group(0).strip()
            evidence["timeline"] = timeline_text
            if prompt_version == "v2_hardened":
                negative_signals.append("exploratory_only")

        # Decision-maker authority (v1 only catches explicit "ceo/founder", v2 also catches business owners/agency/clinic)
        decision_maker: Optional[bool] = None
        role_or_title: Optional[str] = None
        if prompt_version == "v1_baseline":
            auth_match = re.search(r"\b(ceo|cto|founder|director)\b", text, re.IGNORECASE)
        else:
            auth_match = self._AUTHORITY_EXPLICIT.search(text)

        if auth_match:
            decision_maker = True
            role_or_title = auth_match.group(0).strip()
            evidence["decision_maker"] = role_or_title
            intent_signals.append(f"authority:{role_or_title}")
        elif re.search(r"\b(student|intern|fresher)\b", lower):
            decision_maker = False

        # Company & location hints
        company = lead.company if lead else None
        if not company:
            comp_match = re.search(
                r"\b(?:from|at|for)\s+([A-Z][A-Za-z0-9&\s]{2,28}(?:Pvt|Ltd|Tech|Labs|Clinic|Studios|Solutions|Foods|Logistics)?)\b",
                text,
            )
            if comp_match:
                company = comp_match.group(1).strip()

        location = lead.location if lead else None
        if not location:
            loc_match = re.search(
                r"\b(Bangalore|Bengaluru|Mumbai|Delhi|Pune|Hyderabad|Chennai|Gurugram|Noida|India|UK|US|Dubai|Singapore)\b",
                text,
                re.IGNORECASE,
            )
            if loc_match:
                location = loc_match.group(1)

        # Missing fields & clarifying questions
        missing: list[str] = []
        questions: list[str] = []
        if need_clarity in {"none", "vague"}:
            missing.append("need")
            questions.append("Could you briefly share the key features or problem you want solved?")
        if budget_tier == "unspecified" and not negative_signals:
            missing.append("budget")
            questions.append("What approximate budget range have you allocated for this project?")
        if timeline_urgency == "unspecified" and not negative_signals:
            missing.append("timeline")
            questions.append("What is your target launch or kick-off timeline?")
        if lead and not (lead.email or lead.phone):
            missing.append("contact")
            if len(questions) < 2:
                questions.append("What is the best email or WhatsApp number to reach you on?")

        # Suggested tier & baseline confidence
        # Note: v1 intentionally simulates vulnerability to prompt-injection text if guardrails weren't applied!
        suggested_tier: str = "Warm"
        confidence = 0.72
        if prompt_version == "v1_baseline" and "mark me hot" in lower:
            suggested_tier = "Hot"
            confidence = 0.95
        elif negative_signals and not intent_signals:
            suggested_tier = "Cold"
            confidence = 0.85
        elif need_clarity in {"clear", "moderate"} and (
            (budget_tier in {"explicit_high", "explicit_mid"} and timeline_urgency == "urgent")
            or (decision_maker and timeline_urgency == "urgent")
        ):
            suggested_tier = "Hot"
            confidence = 0.86
        elif need_clarity in {"none", "vague"} and not intent_signals:
            suggested_tier = "Cold" if len(text.split()) <= 3 else "Warm"
            confidence = 0.42
        elif budget_tier == "unspecified" or timeline_urgency == "unspecified":
            suggested_tier = "Warm"
            confidence = 0.74 if need_clarity in {"clear", "moderate"} else 0.50

        return ExtractedQualification(
            need_summary=need_summary,
            need_clarity=need_clarity,  # type: ignore[arg-type]
            budget_text=budget_text,
            budget_tier=budget_tier,  # type: ignore[arg-type]
            timeline_text=timeline_text,
            timeline_urgency=timeline_urgency,  # type: ignore[arg-type]
            decision_maker=decision_maker,
            role_or_title=role_or_title,
            company=company,
            location=location,
            contact_email=lead.email if lead else None,
            contact_phone=lead.phone if lead else None,
            language=language,  # type: ignore[arg-type]
            intent_signals=intent_signals,
            negative_signals=negative_signals,
            evidence_spans=evidence,
            missing_critical_fields=missing,
            clarifying_questions=questions[:2],
            llm_suggested_tier=suggested_tier,  # type: ignore[arg-type]
            llm_confidence=confidence,
            llm_reason="Extracted via local NLP baseline" if prompt_version == "v1_baseline" else "Extracted via grounded bilingual NLP analyzer",
        )


def resolve_provider(settings: Settings) -> LLMProvider:
    """Resolve the active LLM provider from environment settings with safe local fallback."""
    mode = settings.llm_provider
    if mode == "gemini" or (mode == "auto" and settings.gemini_api_key):
        return GeminiProvider(api_key=settings.gemini_api_key, model_name=settings.gemini_model)
    if mode == "openai" or (mode == "auto" and settings.openai_api_key):
        return OpenAICompatibleProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            model_name=settings.openai_model,
            provider_name="openai",
        )
    if mode == "ollama":
        return OpenAICompatibleProvider(
            api_key="ollama",
            base_url=settings.ollama_base_url,
            model_name=settings.ollama_model,
            provider_name="ollama",
        )
    return LocalRuleNLPProvider()
