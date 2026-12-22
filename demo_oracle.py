"""Interactive CLI demo for Module 3: Dynamic Reference Oracle Generation."""

import argparse
import json
import uuid
from pathlib import Path

from backend.oracle.builder import OracleBuilder
from backend.oracle.property_generator import PropertyGenerator
from backend.oracle.reference_generator import ReferenceGenerator
from backend.oracle.reviewer import OracleReviewer
from backend.requirements.extractor import RequirementExtractor
from backend.requirements.validator import SpecificationValidator
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification


def _save_specification(
    specification: SoftwareSpecification,
    output_dir: Path = Path("artifacts/specifications"),
) -> Path:
    validation = SpecificationValidator().validate(specification)
    payload = {
        "specification": specification.model_dump(),
        "validation": validation,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    spec_path = output_dir / f"{uuid.uuid4().hex}.json"
    spec_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return spec_path


def build_oracle_from_spec(
    specification: SoftwareSpecification,
    output_dir: Path = Path("artifacts/oracles"),
    builder: OracleBuilder | None = None,
) -> tuple[OracleBundle, Path]:
    """Build an OracleBundle for a validated SoftwareSpecification and save as JSON."""
    active_builder = builder or OracleBuilder()
    oracle = active_builder.build(specification)

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / f"{uuid.uuid4().hex}.json"
    filename.write_text(oracle.model_dump_json(indent=2), encoding="utf-8")
    return oracle, filename


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 3 - Dynamic Reference Oracle Generation"
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Path to a Module 1 SoftwareSpecification JSON artifact.",
    )
    parser.add_argument(
        "-r",
        "--requirement",
        type=str,
        default=None,
        help="Natural-language requirement (runs Module 1 extraction first, then Module 3).",
    )
    parser.add_argument(
        "--reference-model",
        type=str,
        default=None,
        help="Override REFERENCE_MODEL.",
    )
    parser.add_argument(
        "--property-model",
        type=str,
        default=None,
        help="Override PROPERTY_MODEL.",
    )
    parser.add_argument(
        "--reviewer-model",
        type=str,
        default=None,
        help="Override REVIEWER_MODEL.",
    )
    args = parser.parse_args()

    if args.requirement is not None:
        specification = RequirementExtractor().extract(args.requirement)
        saved_spec_path = _save_specification(specification)
        print(f"Specification saved: {saved_spec_path}", flush=True)
        if specification.unresolved_requirements:
            print(
                "\nUnresolved requirements detected:\n- "
                + "\n- ".join(specification.unresolved_requirements),
                flush=True,
            )
            print(
                f"\nResolve these in {saved_spec_path}, then run:\n"
                f"  python demo_oracle.py --spec-file {saved_spec_path}",
                flush=True,
            )
            raise SystemExit(1)
    else:
        spec_path = args.spec_file
        if spec_path is None:
            entered = input("Enter specification JSON path: ").strip().strip('"')
            spec_path = Path(entered)
        data = json.loads(spec_path.read_text(encoding="utf-8"))
        specification = SoftwareSpecification.model_validate(
            data.get("specification", data)
        )

    builder = OracleBuilder(
        reference_generator=ReferenceGenerator(model=args.reference_model),
        property_generator=PropertyGenerator(model=args.property_model),
        reviewer=OracleReviewer(model=args.reviewer_model),
    )
    oracle, filename = build_oracle_from_spec(specification, builder=builder)

    print("\nREFERENCE IMPLEMENTATION\n")
    print(oracle.reference.source_code)

    print("\nGENERATED PROPERTIES\n")
    for prop in oracle.properties:
        print(prop.property_id, prop.description)
        print(prop.assertion_code)
        print("-" * 40)

    print("\nORACLE REVIEW\n")
    print(oracle.review.model_dump_json(indent=2))
    print("\nSTATUS:", oracle.status)
    print("\nOracle saved:", filename)


if __name__ == "__main__":
    main()
