"""Interactive CLI demo for Module 1: Dynamic Requirement Intelligence Engine."""

import argparse
import json
import uuid
from pathlib import Path
from typing import Any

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
) -> tuple[dict[str, Any], Path]:
    """Extract and validate a specification, then persist it as a JSON artifact."""
    active_extractor = extractor or RequirementExtractor()
    active_validator = validator or SpecificationValidator()

    specification = active_extractor.extract(requirement)
    validation = active_validator.validate(specification)

    result = {
        "specification": specification.model_dump(),
        "validation": validation,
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
    args = parser.parse_args()

    if args.requirement is not None:
        requirement = args.requirement
    else:
        entered = input(
            "Enter a programming requirement (leave blank for default employee salary example):\n> "
        ).strip()
        requirement = entered or DEFAULT_REQUIREMENT

    result, filename = process_requirement(requirement)
    print(json.dumps(result, indent=2))
    print(f"\nSpecification saved: {filename}")


if __name__ == "__main__":
    main()
