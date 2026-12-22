"""Interactive CLI demo for Module 4: Dynamic Test Case & Adversarial Input Generation."""

import argparse
from collections import Counter
import json
import uuid
from pathlib import Path

from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.testing.builder import TestSuiteBuilder
from backend.testing.planner import TestPlanner


def build_test_suite_from_objects(
    specification: SoftwareSpecification,
    oracle: OracleBundle,
    output_dir: Path = Path("artifacts/test_suites"),
    builder: TestSuiteBuilder | None = None,
    random_count: int | None = None,
    seed: int | None = None,
) -> tuple[TestSuite, Path]:
    """Build a dynamic TestSuite for a spec + reviewed oracle and save it as JSON."""
    active_builder = builder or TestSuiteBuilder()
    suite = active_builder.build(
        specification,
        oracle,
        random_count=random_count,
        seed=seed,
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    filename = output_dir / f"{uuid.uuid4().hex}.json"
    filename.write_text(suite.model_dump_json(indent=2), encoding="utf-8")
    return suite, filename


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 4 - Dynamic Test & Adversarial Input Generation"
    )
    parser.add_argument(
        "--spec-file",
        type=Path,
        default=None,
        help="Path to a Module 1 SoftwareSpecification JSON artifact.",
    )
    parser.add_argument(
        "--oracle-file",
        type=Path,
        default=None,
        help="Path to a Module 3 reviewed OracleBundle JSON artifact.",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=None,
        help="Number of Hypothesis randomized examples to generate (default: RANDOM_TEST_COUNT / 100).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Hypothesis random seed for reproducibility (default: TEST_SEED / 42).",
    )
    parser.add_argument(
        "--model",
        type=str,
        default=None,
        help="Override TEST_MODEL for test planning.",
    )
    args = parser.parse_args()

    spec_path = args.spec_file
    if spec_path is None:
        entered = input("Enter specification JSON path: ").strip().strip('"')
        spec_path = Path(entered)

    oracle_path = args.oracle_file
    if oracle_path is None:
        entered = input("Enter oracle JSON path: ").strip().strip('"')
        oracle_path = Path(entered)

    spec_data = json.loads(spec_path.read_text(encoding="utf-8"))
    oracle_data = json.loads(oracle_path.read_text(encoding="utf-8"))

    specification = SoftwareSpecification.model_validate(
        spec_data.get("specification", spec_data)
    )
    oracle = OracleBundle.model_validate(oracle_data)

    builder = TestSuiteBuilder(planner=TestPlanner(model=args.model))
    suite, filename = build_test_suite_from_objects(
        specification,
        oracle,
        builder=builder,
        random_count=args.count,
        seed=args.seed,
    )

    print("\n" + "=" * 50)
    print("CODEPROOF AI - DYNAMIC TEST SUITE")
    print("=" * 50)
    print("\nTotal test cases:", len(suite.test_cases))
    print("Hypothesis version:", suite.hypothesis_version)
    print("Seed:", suite.seed)
    print("Generation model:", suite.generation_model)

    categories = Counter(case.category for case in suite.test_cases)
    print("\nTest distribution:")
    for category, count in categories.items():
        print(f"  {category}: {count}")

    print("\nPotential failure modes:")
    for failure in suite.potential_failure_modes:
        print("-", failure)

    print("\nSample generated tests:")
    for case in suite.test_cases[:10]:
        print(case.model_dump_json(indent=2))

    print("\nValidation warnings:")
    for warning in suite.validation_warnings:
        print("-", warning)

    print("\nTest suite saved:", filename)


if __name__ == "__main__":
    main()
