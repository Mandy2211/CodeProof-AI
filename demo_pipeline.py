"""CLI demo for Module 5: execute Modules 1-4 artifacts inside the Docker sandbox."""

import argparse
import json
from collections import Counter
from pathlib import Path

from backend.execution.orchestrator import (
    REFERENCE_ID,
    ExecutionOrchestrator,
    candidates_from_batch,
    save_report,
)
from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.schemas.execution import ExecutionConfig
from backend.schemas.implementation import ImplementationBatch
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


def _load_json(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _ask_path(value: Path | None, prompt: str) -> Path:
    if value is not None:
        return value
    return Path(input(prompt).strip().strip('"'))


def _parse_candidate_arg(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("Use the form ID=path/to/file.py")
    candidate_id, path = value.split("=", 1)
    return candidate_id.strip(), Path(path.strip().strip('"'))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 5 - Isolated Code Execution Engine"
    )
    parser.add_argument("--spec-file", type=Path, help="Module 1 specification JSON")
    parser.add_argument("--oracle-file", type=Path, help="Module 3 reviewed oracle JSON")
    parser.add_argument("--suite-file", type=Path, help="Module 4 test suite JSON")
    parser.add_argument(
        "--implementations-file",
        type=Path,
        help="Module 2 ImplementationBatch JSON (candidates are read from it)",
    )
    parser.add_argument(
        "--candidate",
        type=_parse_candidate_arg,
        action="append",
        default=[],
        metavar="ID=FILE.py",
        help="Extra candidate from a Python source file (repeatable)",
    )
    parser.add_argument("--max-tests", type=int, default=20)
    parser.add_argument("--max-property-checks", type=int, default=20)
    parser.add_argument("--timeout", type=float, default=3.0, help="Per-call timeout (s)")
    args = parser.parse_args()

    spec_path = _ask_path(args.spec_file, "Specification path: ")
    oracle_path = _ask_path(args.oracle_file, "Oracle path: ")
    suite_path = _ask_path(args.suite_file, "Test suite path: ")

    spec_data = _load_json(spec_path)
    specification = SoftwareSpecification.model_validate(
        spec_data.get("specification", spec_data)
    )
    oracle = OracleBundle.model_validate(_load_json(oracle_path))
    test_suite = TestSuite.model_validate(_load_json(suite_path))

    candidates: dict[str, str] = {}
    if args.implementations_file:
        batch = ImplementationBatch.model_validate(_load_json(args.implementations_file))
        candidates.update(candidates_from_batch(batch, specification))
    for candidate_id, path in args.candidate:
        if candidate_id in candidates:
            raise SystemExit(f"Duplicate candidate identifier: {candidate_id}")
        candidates[candidate_id] = path.read_text(encoding="utf-8")

    if not candidates:
        count = int(input("Number of candidate implementations: "))
        for index in range(count):
            candidate_id = input(f"Candidate {index + 1} identifier: ").strip()
            path = Path(input("Python source file path: ").strip().strip('"'))
            candidates[candidate_id] = path.read_text(encoding="utf-8")

    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=args.timeout))
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    report = ExecutionOrchestrator(sandbox).execute_suite(
        specification=specification,
        candidates=candidates,
        oracle=oracle,
        test_suite=test_suite,
        max_tests=args.max_tests,
        max_property_checks=args.max_property_checks,
    )
    path = save_report(report)

    print("\n" + "=" * 50)
    print("CODEPROOF AI - EXECUTION SUMMARY")
    print("=" * 50)
    print("Tests executed:", len(report.records))
    implementations = [REFERENCE_ID, *report.candidate_ids]
    for implementation_id in implementations:
        statuses = Counter(
            (
                record.reference
                if implementation_id == REFERENCE_ID
                else record.candidates[implementation_id]
            ).status
            for record in report.records
        )
        agree = sum(
            1
            for record in report.records
            if implementation_id != REFERENCE_ID
            and record.reference.status == "success"
            and record.candidates[implementation_id].status == "success"
            and record.candidates[implementation_id].output == record.reference.output
        )
        properties = Counter(
            result.status
            for record in report.records
            for result in record.properties.get(implementation_id, [])
        )
        line = f"\n{implementation_id}: {dict(statuses)}"
        if implementation_id != REFERENCE_ID:
            line += f" | output matches reference on {agree} tests"
        if properties:
            line += f" | properties {dict(properties)}"
        print(line)
    if report.property_checks_skipped:
        print("\nProperty checks skipped (budget):", report.property_checks_skipped)
    print("\nRaw agreement is evidence only; Module 6 decides what counts as a failure.")
    print("\nExecution report saved:", path)


if __name__ == "__main__":
    main()
