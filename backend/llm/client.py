"""Provider-independent LLM client built on LiteLLM."""

import json
import re
from typing import Any
from litellm import completion


_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)\n?```", re.DOTALL | re.IGNORECASE)


def _extract_json_object(raw: str) -> dict[str, Any]:
    """Parse a JSON object from raw LLM text, tolerating fences or surrounding prose."""
    text = raw.strip()
    candidates = [text]

    fence_match = _FENCE_RE.search(text)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    decoder = json.JSONDecoder()
    for idx, ch in enumerate(text):
        if ch == "{":
            try:
                parsed, _ = decoder.raw_decode(text, idx)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue

    raise ValueError(f"LLM response did not contain a valid JSON object: {raw[:200]!r}")


class LLMClient:
    """Reusable LiteLLM wrapper supporting plain text and JSON generation."""

    def __init__(self, model: str, temperature: float = 0.0, max_retries: int = 2):
        if not model or not model.strip():
            raise ValueError("LLM model identifier must not be empty")
        self.model = model
        self.temperature = temperature
        self.max_retries = max_retries

    def generate(self, system_prompt: str, user_prompt: str) -> str:
        """Generate a raw text completion for the given system and user prompts."""
        response = completion(
            model=self.model,
            temperature=self.temperature,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        )
        content = response.choices[0].message.content
        if not content or not content.strip():
            raise ValueError("Empty LLM response")
        return content

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        retries: int | None = None,
    ) -> dict[str, Any]:
        """Generate and parse a JSON object, retrying if the model returns malformed JSON."""
        attempts = (self.max_retries if retries is None else retries) + 1
        current_prompt = user_prompt
        last_error: Exception | None = None

        for _ in range(attempts):
            raw = self.generate(system_prompt, current_prompt)
            try:
                return _extract_json_object(raw)
            except ValueError as exc:
                last_error = exc
                current_prompt = (
                    f"{user_prompt}\n\n"
                    "IMPORTANT: Your previous response was not a valid JSON object. "
                    "Return ONLY a single valid JSON object with no markdown fences or extra commentary."
                )

        raise ValueError(f"Failed to obtain valid JSON after {attempts} attempt(s): {last_error}")
