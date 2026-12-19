"""Interactive CLI demo for Module 1: Dynamic Requirement Intelligence Engine."""

import argparse
import json
import uuid
from pathlib import Path
from typing import Any

from backend.config import get_configured_providers, get_provider_models, get_spec_model
from backend.requirements.extractor import RequirementExtractor
from backend.requirements.validator import SpecificationValidator


DEFAULT_REQUIREMENT = (
    "Write a Python function that accepts a list of employee records and "
    "returns the three highest-paid employees in descending salary order."
)


def process_requirement(
    requirement: str,
    output_dir: Path = Path("artifacts/specifications"),
    extractor: RequirementExtractor | None = None,
    validator: SpecificationValidator | None = None,
    model: str | None = None,
    use_fallbacks: bool = True,
) -> tuple[dict[str, Any], Path]:
    """Extract and validate a specification, then persist it as a JSON artifact."""
    active_extractor = extractor or RequirementExtractor(
        model=model,
        use_fallbacks=use_fallbacks,
    )
    active_validator = validator or SpecificationValidator()

    specification = active_extractor.extract(requirement)
    validation = active_validator.validate(specification)

    primary_model = getattr(active_extractor.client, "model", model)
    model_used = getattr(active_extractor, "last_model_used", None) or primary_model

    result = {
        "specification": specification.model_dump(),
        "validation": validation,
        "metadata": {
            "primary_model": primary_model,
            "model_used": model_used,
            "fallback_models": getattr(active_extractor.client, "fallback_models", []),
            "configured_providers": get_configured_providers(),
        },
    }

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / f"{uuid.uuid4().hex}.json"
    filename.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result, filename


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 1 - Dynamic Requirement Intelligence Engine"
    )
    parser.add_argument(
        "-r",
        "--requirement",
        type=str,
        default=None,
        help="Natural-language requirement to convert into a structured specification.",
    )
    parser.add_argument(
        "-m",
        "--model",
        type=str,
        default=None,
        help="Override SPEC_MODEL (e.g. groq/openai/gpt-oss-120b, openrouter/recursive/flint-v1.1:free, gemini/gemini-3.5-flash-lite).",
    )
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="Disable automatic fallback to other configured free-tier providers.",
    )
    parser.add_argument(
        "--check-providers",
        action="store_true",
        help="Print configured providers and resolved models from .env and exit.",
    )
    args = parser.parse_args()

    if args.check_providers:
        info = {
            "spec_model": get_spec_model(),
            "configured_providers": get_configured_providers(),
            "provider_models": get_provider_models(),
        }
        print(json.dumps(info, indent=2))
        return

    if args.requirement is not None:
        requirement = args.requirement
    else:
        entered = input(
            "Enter a programming requirement (leave blank for default employee salary example):\n> "
        ).strip()
        requirement = entered or DEFAULT_REQUIREMENT

    result, filename = process_requirement(
        requirement,
        model=args.model,
        use_fallbacks=not args.no_fallback,
    )
    print(json.dumps(result, indent=2))
    print(f"\nSpecification saved: {filename}")


if __name__ == "__main__":
    main()
