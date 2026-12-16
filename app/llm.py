"""LLM provider abstraction for Gemini and Ollama with disk caching, retry, and fallback."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import TypeVar

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
import ollama
from pydantic import BaseModel, ValidationError

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class RateLimitError(Exception):
    """Raised when an LLM provider returns HTTP 429 or quota exhaustion."""


class LLMCallError(Exception):
    """Raised when a provider call fails due to network, auth, or runtime errors."""


class LLMUnavailableError(Exception):
    """Raised when both primary and fallback providers fail."""


class LLMParseError(Exception):
    """Raised when LLM JSON output fails Pydantic validation after retry."""


@dataclass
class LLMCallMeta:
    """Operational telemetry returned alongside a cached or live LLM response."""

    cache_hit: bool = False
    provider_used: str = ""
    model_used: str = ""
    llm_calls: int = 0
    fallback_used: bool = False
    error_events: list[tuple[str, str]] = field(default_factory=list)


class LLMProvider(ABC):
    """Minimal provider interface so Gemini and Ollama can swap via config."""

    provider_name: str
    model_name: str

    @abstractmethod
    def generate_json(self, system_prompt: str, user_prompt: str, schema: type[T]) -> str:
        """Return a JSON string matching the requested Pydantic schema."""

    @abstractmethod
    def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        """Return a plain-text completion."""


class GeminiProvider(LLMProvider):
    """Google Gemini free-tier provider via google-genai SDK."""

    def __init__(self, api_key: str, model_name: str) -> None:
        if not api_key:
            raise LLMCallError("GEMINI_API_KEY is not configured")
        self.provider_name = "gemini"
        self.model_name = model_name
        self.client = genai.Client(api_key=api_key)

    def _is_retryable(self, exc: Exception) -> bool:
        msg = str(exc).upper()
        code = getattr(exc, "code", None)
        status = getattr(exc, "status_code", None)
        return (
            code in (429, 500, 502, 503, 504)
            or status in (429, 500, 502, 503, 504)
            or "429" in msg
            or "503" in msg
            or "RESOURCE_EXHAUSTED" in msg
            or "UNAVAILABLE" in msg
        )

    def _build_config(self, system_prompt: str, schema: type[T] | None, use_thinking: bool) -> types.GenerateContentConfig:
        kwargs: dict = {
            "system_instruction": system_prompt,
            "temperature": 0.2,
        }
        if schema is not None:
            kwargs["response_mime_type"] = "application/json"
            kwargs["response_schema"] = schema
        if use_thinking:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=types.ThinkingLevel.LOW)
        return types.GenerateContentConfig(**kwargs)

    def _call(self, system_prompt: str, user_prompt: str, schema: type[T] | None) -> str:
        for use_thinking in (True, False):
            try:
                config = self._build_config(system_prompt, schema, use_thinking=use_thinking)
                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=user_prompt,
                    config=config,
                )
                return response.text or ""
            except genai_errors.APIError as exc:
                if self._is_retryable(exc):
                    raise RateLimitError(str(exc)) from exc
                # Retry once without thinking_config if the model rejects thinking_level
                if use_thinking and "thinking" in str(exc).lower():
                    continue
                raise LLMCallError(str(exc)) from exc
            except Exception as exc:
                if self._is_retryable(exc):
                    raise RateLimitError(str(exc)) from exc
                raise LLMCallError(str(exc)) from exc
        raise LLMCallError("Gemini request failed")

    def generate_json(self, system_prompt: str, user_prompt: str, schema: type[T]) -> str:
        return self._call(system_prompt, user_prompt, schema=schema)

    def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        return self._call(system_prompt, user_prompt, schema=None)


class OllamaProvider(LLMProvider):
    """Local Ollama provider for zero-cost offline inference and fallback."""

    def __init__(self, model_name: str, host: str = "http://localhost:11434") -> None:
        self.provider_name = "ollama"
        self.model_name = model_name
        self.client = ollama.Client(host=host)

    def _is_rate_limit(self, exc: Exception) -> bool:
        return "429" in str(exc)

    def generate_json(self, system_prompt: str, user_prompt: str, schema: type[T]) -> str:
        try:
            res = self.client.chat(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                format=schema.model_json_schema(),
                options={"temperature": 0.2},
            )
            return res["message"]["content"]
        except Exception as exc:
            if self._is_rate_limit(exc):
                raise RateLimitError(str(exc)) from exc
            raise LLMCallError(str(exc)) from exc

    def generate_text(self, system_prompt: str, user_prompt: str) -> str:
        try:
            res = self.client.chat(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                options={"temperature": 0.2},
            )
            return res["message"]["content"]
        except Exception as exc:
            if self._is_rate_limit(exc):
                raise RateLimitError(str(exc)) from exc
            raise LLMCallError(str(exc)) from exc


class DiskCache:
    """Content-addressed JSON response cache on disk keyed by (model, prompt)."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(model_id: str, system_prompt: str, user_prompt: str, schema_name: str) -> str:
        payload = json.dumps(
            {
                "model": model_id,
                "system": system_prompt,
                "prompt": user_prompt,
                "schema": schema_name,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict | None:
        path = self.cache_dir / f"{key}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def set(self, key: str, value: dict) -> None:
        path = self.cache_dir / f"{key}.json"
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_json_block(raw: str) -> str:
    """Strip optional markdown code fences or prose around a JSON object."""
    text = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence:
        return fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def build_provider(name: str, cfg: Settings) -> LLMProvider | None:
    """Instantiate a configured provider by name ('gemini', 'ollama', or 'none')."""
    normalized = (name or "").strip().lower()
    if normalized in ("", "none"):
        return None
    if normalized == "gemini":
        return GeminiProvider(api_key=cfg.gemini_api_key, model_name=cfg.gemini_model)
    if normalized == "ollama":
        return OllamaProvider(model_name=cfg.ollama_model, host=cfg.ollama_host)
    raise ValueError(f"Unsupported LLM provider: {name}")


class LLMService:
    """Coordinates disk caching, 429 backoff retries, provider fallback, and Pydantic parsing."""

    def __init__(
        self,
        settings: Settings | None = None,
        primary: LLMProvider | None = None,
        fallback: LLMProvider | None = None,
        retry_delays: tuple[float, ...] = (1.0, 2.0),
    ) -> None:
        self.cfg = settings or get_settings()
        self.cache = DiskCache(self.cfg.cache_dir)
        self.retry_delays = retry_delays
        self._primary = primary
        self._fallback = fallback
        self._extra_fallbacks: list[LLMProvider] = []
        self._init_errors: list[tuple[str, str]] = []
        self._providers_initialized = primary is not None or fallback is not None

    def _init_providers(self) -> None:
        if self._providers_initialized:
            return
        try:
            self._primary = build_provider(self.cfg.llm_provider, self.cfg)
        except Exception as exc:
            logger.warning("Primary provider init failed: %s", exc)
            self._init_errors.append(("llm_error", f"Primary init failed: {exc}"))
            self._primary = None

        # Free-tier Flash-Lite fallback before local Ollama fallback
        if (
            self.cfg.llm_provider.lower() == "gemini"
            and self.cfg.gemini_fallback_model
            and self.cfg.gemini_fallback_model != self.cfg.gemini_model
            and self.cfg.gemini_api_key
        ):
            try:
                self._extra_fallbacks.append(
                    GeminiProvider(api_key=self.cfg.gemini_api_key, model_name=self.cfg.gemini_fallback_model)
                )
            except Exception as exc:
                self._init_errors.append(("llm_error", f"Gemini fallback init failed: {exc}"))

        try:
            if self.cfg.fallback_provider != self.cfg.llm_provider:
                fb = build_provider(self.cfg.fallback_provider, self.cfg)
                if fb is not None:
                    self._fallback = fb
        except Exception as exc:
            logger.warning("Fallback provider init failed: %s", exc)
            self._init_errors.append(("llm_error", f"Fallback init failed: {exc}"))
            self._fallback = None
        self._providers_initialized = True

    def _cache_model_label(self) -> str:
        if self.cfg.llm_provider.lower() == "ollama":
            return f"ollama:{self.cfg.ollama_model}"
        return f"gemini:{self.cfg.gemini_model}"

    def _call_with_retry_and_fallback(
        self,
        fn_name: str,
        system_prompt: str,
        user_prompt: str,
        schema: type[T] | None,
        meta: LLMCallMeta,
    ) -> str:
        self._init_providers()
        meta.error_events.extend(self._init_errors)
        providers: list[tuple[LLMProvider, bool]] = []
        if self._primary is not None:
            providers.append((self._primary, False))
        for extra_fb in self._extra_fallbacks:
            providers.append((extra_fb, True))
        if self._fallback is not None:
            providers.append((self._fallback, True))

        if not providers:
            meta.error_events.append(("llm_error", "No LLM provider configured or available"))
            raise LLMUnavailableError("No LLM provider available")

        last_err: Exception | None = None
        for provider, is_fallback in providers:
            if is_fallback:
                meta.fallback_used = True
                meta.error_events.append(("fallback_used", f"Switched to {provider.provider_name}:{provider.model_name}"))

            attempts = len(self.retry_delays) + 1
            for attempt in range(attempts):
                try:
                    meta.llm_calls += 1
                    if fn_name == "json":
                        assert schema is not None
                        raw = provider.generate_json(system_prompt, user_prompt, schema)
                    else:
                        raw = provider.generate_text(system_prompt, user_prompt)
                    meta.provider_used = provider.provider_name
                    meta.model_used = provider.model_name
                    return raw
                except RateLimitError as exc:
                    last_err = exc
                    meta.error_events.append(("llm_error", f"429 from {provider.provider_name}: {exc}"))
                    if attempt < len(self.retry_delays):
                        time.sleep(self.retry_delays[attempt])
                        continue
                    break
                except LLMCallError as exc:
                    last_err = exc
                    meta.error_events.append(("llm_error", f"Error from {provider.provider_name}: {exc}"))
                    break

        raise LLMUnavailableError(f"All LLM providers failed: {last_err}")

    def call_json(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        use_cache: bool = True,
    ) -> tuple[T, LLMCallMeta]:
        """Call the LLM for structured JSON validated against `schema`, with cache and 1 parse retry."""
        meta = LLMCallMeta()
        cache_key = DiskCache.make_key(self._cache_model_label(), system_prompt, user_prompt, schema.__name__)
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None and "raw" in cached:
                try:
                    parsed = schema.model_validate_json(cached["raw"])
                    meta.cache_hit = True
                    meta.provider_used = cached.get("provider", self.cfg.llm_provider)
                    meta.model_used = cached.get("model", self._cache_model_label())
                    return parsed, meta
                except ValidationError:
                    pass

        last_parse_err: Exception | None = None
        for parse_attempt in range(2):
            prompt_to_send = user_prompt
            if parse_attempt == 1:
                prompt_to_send = (
                    f"{user_prompt}\n\n"
                    f"IMPORTANT: Return ONLY a valid JSON object matching {list(schema.model_fields.keys())}."
                )
            raw = self._call_with_retry_and_fallback("json", system_prompt, prompt_to_send, schema, meta)
            cleaned = _extract_json_block(raw)
            try:
                parsed = schema.model_validate_json(cleaned)
                if use_cache:
                    self.cache.set(
                        cache_key,
                        {
                            "raw": parsed.model_dump_json(),
                            "provider": meta.provider_used,
                            "model": meta.model_used,
                        },
                    )
                return parsed, meta
            except ValidationError as exc:
                last_parse_err = exc
                meta.error_events.append(("llm_error", f"JSON parse attempt {parse_attempt + 1} failed: {exc}"))

        raise LLMParseError(f"Failed to parse {schema.__name__} after 2 attempts: {last_parse_err}")

    def call_text(
        self,
        system_prompt: str,
        user_prompt: str,
        use_cache: bool = True,
    ) -> tuple[str, LLMCallMeta]:
        """Call the LLM for plain text (used for handoff summaries), with disk caching."""
        meta = LLMCallMeta()
        cache_key = DiskCache.make_key(self._cache_model_label(), system_prompt, user_prompt, "text")
        if use_cache:
            cached = self.cache.get(cache_key)
            if cached is not None and isinstance(cached.get("text"), str):
                meta.cache_hit = True
                meta.provider_used = cached.get("provider", self.cfg.llm_provider)
                meta.model_used = cached.get("model", self._cache_model_label())
                return cached["text"], meta

        raw = self._call_with_retry_and_fallback("text", system_prompt, user_prompt, None, meta)
        text = raw.strip()
        if use_cache and text:
            self.cache.set(
                cache_key,
                {
                    "text": text,
                    "provider": meta.provider_used,
                    "model": meta.model_used,
                },
            )
        return text, meta
