"""Provider-independent LLM client built on LiteLLM with free-tier resilience."""

import json
import os
import re
import time
from typing import Any

# Ensure LiteLLM does not block startup/tests fetching remote pricing JSON.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm
from litellm import completion

litellm.drop_params = True
from litellm.exceptions import (
    APIConnectionError,
    InternalServerError,
    RateLimitError,
    ServiceUnavailableError,
    Timeout,
)

from backend.config import normalize_model_name


_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?```", re.DOTALL | re.IGNORECASE)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_TRANSIENT_EXCEPTIONS = (
    RateLimitError,
    ServiceUnavailableError,
    APIConnectionError,
    Timeout,
    InternalServerError,
)


def _extract_json_object(raw: str) -> dict[str, Any]:
    """Parse a JSON object from raw LLM text, tolerating think blocks, fences, or prose."""
    cleaned = _THINK_RE.sub("", raw).strip()
    candidates = [cleaned]

    fence_match = _FENCE_RE.search(cleaned)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # Avoid silently returning a nested sub-object when a top-level JSON object was truncated.
    if cleaned.startswith("{"):
        raise ValueError(
            f"Top-level JSON object is malformed or truncated: {raw[:200]!r}"
        )

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(cleaned):
        if ch == "{":
            try:
                parsed, _ = decoder.raw_decode(cleaned, idx)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue

    raise ValueError(f"LLM response did not contain a valid JSON object: {raw[:200]!r}")


def _is_transient_error(exc: Exception) -> bool:
    if isinstance(exc, _TRANSIENT_EXCEPTIONS):
        return True
    status_code = getattr(exc, "status_code", None)
    if status_code in (408, 429, 500, 502, 503, 504):
        return True
    text = str(exc).lower()
    return any(
        token in text
        for token in ("rate limit", "rate_limit", "429", "temporarily unavailable", "timeout")
    )


class LLMClient:
    """Reusable LiteLLM wrapper supporting retries, JSON repair, and provider fallbacks."""

    def __init__(
        self,
        model: str,
        temperature: float = 0.0,
        max_retries: int = 2,
        fallback_models: list[str] | None = None,
        timeout: float = 45.0,
        retry_delay: float = 1.0,
        max_api_retries: int = 2,
        max_tokens: int | None = None,
    ):
        if not model or not model.strip():
            raise ValueError("LLM model identifier must not be empty")
        self.model = normalize_model_name(model)
        self.temperature = temperature
        self.max_retries = max_retries
        self.timeout = timeout
        self.retry_delay = retry_delay
        self.max_api_retries = max_api_retries
        self.max_tokens = max_tokens

        seen = {self.model}
        normalized_fallbacks: list[str] = []
        for candidate in fallback_models or []:
            if candidate and candidate.strip():
                norm = normalize_model_name(candidate)
                if norm not in seen:
                    seen.add(norm)
                    normalized_fallbacks.append(norm)
        self.fallback_models = normalized_fallbacks
        self.last_model_used: str | None = None

    def _model_candidates(self) -> list[str]:
        return [self.model, *self.fallback_models]

    def _call_model(self, model: str, system_prompt: str, user_prompt: str) -> str:
        last_error: Exception | None = None
        for attempt in range(self.max_api_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": model,
                    "temperature": self.temperature,
                    "timeout": self.timeout,
                    "num_retries": 0,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                if self.max_tokens is not None:
                    kwargs["max_tokens"] = self.max_tokens
                response = completion(**kwargs)
                content = response.choices[0].message.content
                if not content or not content.strip():
                    raise ValueError("Empty LLM response")
                self.last_model_used = model
                return content
            except Exception as exc:
                last_error = exc
                if attempt < self.max_api_retries and _is_transient_error(exc):
                    delay = self.retry_delay * (2**attempt)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                raise

        raise last_error  # pragma: no cover

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Generate a raw text completion, falling back across configured models on error."""
        last_error: Exception | None = None
        for model in self._model_candidates():
            try:
                return self._call_model(model, system_prompt, user_prompt)
            except Exception as exc:
                last_error = exc
        assert last_error is not None
        raise last_error

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        retries: int | None = None,
    ) -> dict[str, Any]:
        """Generate and parse a JSON object, retrying malformed JSON and falling back on failure."""
        attempts = (self.max_retries if retries is None else retries) + 1
        last_error: Exception | None = None

        for model in self._model_candidates():
            current_prompt = user_prompt
            for _ in range(attempts):
                try:
                    raw = self._call_model(model, system_prompt, current_prompt)
                except Exception as exc:
                    last_error = exc
                    break

                try:
                    return _extract_json_object(raw)
                except ValueError as exc:
                    last_error = exc
                    current_prompt = (
                        f"{user_prompt}\n\n"
                        "IMPORTANT: Your previous response was not a valid JSON object. "
                        "Return ONLY a single valid JSON object with no markdown fences or extra commentary."
                    )

        raise ValueError(
            f"Failed to obtain valid JSON after trying model(s) {self._model_candidates()}: {last_error}"
        )
