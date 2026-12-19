"""Interactive CLI demo for Module 1 (Requirement Extraction) and Module 2 (Multi-LLM Generation)."""

import argparse
import json
import uuid
from pathlib import Path
from typing import Any

from backend.config import get_configured_providers, get_provider_models, get_spec_model
from backend.generation.generator import MultiLLMGenerator
from backend.requirements.extractor import RequirementExtractor
from backend.requirements.validator import SpecificationValidator
from backend.schemas.specification import SoftwareSpecification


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


def generate_implementations(
    spec: SoftwareSpecification,
    output_dir: Path = Path("artifacts/implementations"),
    generator: MultiLLMGenerator | None = None,
    models: dict[str, str] | list[str] | None = None,
    parallel: bool = True,
) -> tuple[dict[str, Any], Path]:
    """Generate candidate implementations across all configured models and save JSON artifact."""
    active_generator = generator or MultiLLMGenerator(
        models=models,
        parallel=parallel,
    )
    batch = active_generator.generate(spec)
    result = batch.model_dump()

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / f"{uuid.uuid4().hex}.json"
    filename.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result, filename


def _load_spec_from_file(spec_path: Path) -> SoftwareSpecification:
    raw = json.loads(spec_path.read_text(encoding="utf-8"))
    spec_data = raw.get("specification", raw)
    return SoftwareSpecification.model_validate(spec_data)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI - Module 1 & Module 2 CLI"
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
        help="Override SPEC_MODEL for Module 1 extraction.",
    )
    parser.add_argument(
        "--no-fallback",
        action="store_true",
        help="Disable automatic fallback for Module 1 specification extraction.",
    )
    parser.add_argument(
        "--generate",
        action="store_true",
        help="Run Module 2 after Module 1 to generate implementations from all configured models.",
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Run Module 2 directly on an existing specification JSON artifact.",
    )
    parser.add_argument(
        "--no-parallel",
        action="store_true",
        help="Run Module 2 candidate generation sequentially instead of in parallel.",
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

    if args.spec_file is not None:
        spec = _load_spec_from_file(args.spec_file)
        batch_result, impl_file = generate_implementations(
            spec,
            parallel=not args.no_parallel,
        )
        print(json.dumps(batch_result, indent=2))
        print(f"\nImplementations saved: {impl_file}")
        return

    if args.requirement is not None:
        requirement = args.requirement
    else:
        entered = input(
            "Enter a programming requirement (leave blank for default employee salary example):\n> "
        ).strip()
        requirement = entered or DEFAULT_REQUIREMENT

    spec_result, spec_file = process_requirement(
        requirement,
        model=args.model,
        use_fallbacks=not args.no_fallback,
    )
    print(json.dumps(spec_result, indent=2), flush=True)
    print(f"\nSpecification saved: {spec_file}", flush=True)

    if args.generate:
        spec = SoftwareSpecification.model_validate(spec_result["specification"])
        batch_result, impl_file = generate_implementations(
            spec,
            parallel=not args.no_parallel,
        )
        print(json.dumps(batch_result, indent=2), flush=True)
        print(f"\nImplementations saved: {impl_file}", flush=True)


if __name__ == "__main__":
    main()
