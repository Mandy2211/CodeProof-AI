"""Application configuration for CodeProof AI."""

import os
from dotenv import load_dotenv

load_dotenv()

SPEC_MODEL: str | None = os.getenv("SPEC_MODEL", "").strip() or None


def get_spec_model() -> str:
    """Return the configured SPEC_MODEL or raise a clear configuration error."""
    model = os.getenv("SPEC_MODEL", "").strip() or SPEC_MODEL
    if not model:
        raise ValueError("SPEC_MODEL is missing from .env")
    return model
