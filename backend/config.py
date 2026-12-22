"""Application configuration and multi-provider model resolution for CodeProof AI."""

import os
from pathlib import Path
from dotenv import load_dotenv

_ROOT_DIR = Path(__file__).resolve().parent.parent
_ENV_PATH = _ROOT_DIR / ".env"

load_dotenv(dotenv_path=_ENV_PATH, override=False)

# Avoid blocking startup or offline tests on remote LiteLLM pricing fetches.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

DEFAULT_GEMINI_MODEL = "gemini/gemini-3.5-flash-lite"

_KNOWN_PREFIXES = (
    "groq/",
    "gemini/",
    "openrouter/",
    "openai/",
    "anthropic/",
    "azure/",
    "bedrock/",
    "vertex_ai/",
    "cohere/",
    "mistral/",
    "ollama/",
    "huggingface/",
    "together_ai/",
    "deepinfra/",
    "perplexity/",
    "deepseek/",
    "xai/",
)

_PROVIDER_KEY_MAP = {
    "groq": "GROQ_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
}


def _is_placeholder(value: str | None) -> bool:
    if not value:
        return True
    upper = value.strip().upper()
    return not upper or "YOUR_" in upper or upper.startswith("<")


def normalize_model_name(model: str, provider_hint: str | None = None) -> str:
    """Normalize a model string into a LiteLLM-compatible provider/model identifier."""
    cleaned = model.strip()
    if not cleaned:
        raise ValueError("Model name cannot be empty")

    if provider_hint == "openrouter":
        return cleaned if cleaned.startswith("openrouter/") else f"openrouter/{cleaned}"
    if provider_hint == "groq":
        return cleaned if cleaned.startswith("groq/") else f"groq/{cleaned}"
    if provider_hint == "gemini":
        return cleaned if cleaned.startswith("gemini/") else f"gemini/{cleaned}"

    if cleaned.startswith(_KNOWN_PREFIXES):
        return cleaned

    # OpenRouter free-tier models commonly end with ':free' (e.g. 'recursive/flint-v1.1:free')
    if cleaned.endswith(":free"):
        return f"openrouter/{cleaned}"

    return cleaned


def get_configured_providers() -> list[str]:
    """Return provider names that currently have a non-empty API key in the environment."""
    return [
        provider
        for provider, env_var in _PROVIDER_KEY_MAP.items()
        if not _is_placeholder(os.getenv(env_var))
    ]


def get_provider_models() -> dict[str, str]:
    """Return normalized active models for configured providers (groq, openrouter, gemini)."""
    models: dict[str, str] = {}

    if not _is_placeholder(os.getenv("GROQ_API_KEY")):
        groq_model = os.getenv("GROQ_MODEL", "").strip()
        if not _is_placeholder(groq_model):
            models["groq"] = normalize_model_name(groq_model, provider_hint="groq")

    if not _is_placeholder(os.getenv("OPENROUTER_API_KEY")):
        openrouter_model = os.getenv("OPENROUTER_MODEL", "").strip()
        if not _is_placeholder(openrouter_model):
            models["openrouter"] = normalize_model_name(
                openrouter_model, provider_hint="openrouter"
            )

    if not _is_placeholder(os.getenv("GEMINI_API_KEY")):
        gemini_model = os.getenv("GEMINI_MODEL", "").strip()
        if _is_placeholder(gemini_model):
            models["gemini"] = DEFAULT_GEMINI_MODEL
        else:
            models["gemini"] = normalize_model_name(gemini_model, provider_hint="gemini")

    return models


def get_spec_model() -> str:
    """Return the normalized SPEC_MODEL, or fall back to a configured provider model."""
    spec_model = os.getenv("SPEC_MODEL", "").strip()
    if not _is_placeholder(spec_model):
        return normalize_model_name(spec_model)

    provider_models = get_provider_models()
    for preferred in ("groq", "openrouter", "gemini"):
        if preferred in provider_models:
            return provider_models[preferred]

    raise ValueError(
        "SPEC_MODEL is missing from .env and no provider models/API keys are configured"
    )


def get_fallback_models(primary_model: str | None = None) -> list[str]:
    """Return deduplicated fallback models from other configured free-tier providers."""
    primary = normalize_model_name(primary_model) if primary_model else None
    fallbacks: list[str] = []
    for provider in ("groq", "openrouter", "gemini"):
        candidate = get_provider_models().get(provider)
        if candidate and candidate != primary and candidate not in fallbacks:
            fallbacks.append(candidate)
    return fallbacks


def _resolve_optional_model(env_var: str) -> str | None:
    value = os.getenv(env_var, "").strip()
    if _is_placeholder(value):
        return None
    return normalize_model_name(value)


def get_reference_model() -> str:
    """Return REFERENCE_MODEL if configured, otherwise fall back to SPEC_MODEL."""
    return _resolve_optional_model("REFERENCE_MODEL") or get_spec_model()


def get_property_model() -> str:
    """Return PROPERTY_MODEL if configured, otherwise fall back to SPEC_MODEL."""
    return _resolve_optional_model("PROPERTY_MODEL") or get_spec_model()


def get_reviewer_model() -> str:
    """Return REVIEWER_MODEL, preferring an independent model family when available."""
    explicit = _resolve_optional_model("REVIEWER_MODEL")
    if explicit:
        return explicit

    reference_model = get_reference_model()
    provider_models = get_provider_models()
    for preferred in ("gemini", "groq", "openrouter"):
        candidate = provider_models.get(preferred)
        if candidate and candidate != reference_model:
            return candidate

    return get_spec_model()


def get_test_model() -> str:
    """Return TEST_MODEL if configured, otherwise fall back to SPEC_MODEL."""
    return _resolve_optional_model("TEST_MODEL") or get_spec_model()


def get_test_seed() -> int:
    """Return TEST_SEED from environment (default: 42)."""
    return int(os.getenv("TEST_SEED", "42"))


def get_random_test_count() -> int:
    """Return RANDOM_TEST_COUNT from environment (default: 100)."""
    return int(os.getenv("RANDOM_TEST_COUNT", "100"))


SPEC_MODEL: str | None = _resolve_optional_model("SPEC_MODEL")
REFERENCE_MODEL: str | None = _resolve_optional_model("REFERENCE_MODEL") or SPEC_MODEL
PROPERTY_MODEL: str | None = _resolve_optional_model("PROPERTY_MODEL") or SPEC_MODEL
REVIEWER_MODEL: str | None = _resolve_optional_model("REVIEWER_MODEL") or SPEC_MODEL
TEST_MODEL: str | None = _resolve_optional_model("TEST_MODEL") or SPEC_MODEL
TEST_SEED: int = get_test_seed()
RANDOM_TEST_COUNT: int = get_random_test_count()
