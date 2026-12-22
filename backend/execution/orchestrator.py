"""Module 5 orchestrator: runs reference, candidates, and properties over a test suite."""

import hashlib
import uuid
from pathlib import Path

from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.schemas.execution import ExecutionReport, TestExecutionRecord
from backend.schemas.implementation import ImplementationBatch
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


REFERENCE_ID = "__reference__"


def specification_hash(specification: SoftwareSpecification) -> str:
    """Hash used by Modules 3-5 to bind artifacts to one specification."""
    return hashlib.sha256(
        specification.model_dump_json().encode("utf-8")
    ).hexdigest()


def candidates_from_batch(
    batch: ImplementationBatch,
    specification: SoftwareSpecification | None = None,
) -> dict[str, str]:
    """Extract executable candidate source code from a Module 2 ImplementationBatch.

    Skips candidates that failed generation, are syntactically invalid, or lack the
    entry point. If ``specification`` is given, the batch must have been generated
    from exactly that specification.
    """
    if specification is not None:
        if specification_hash(batch.specification) != specification_hash(specification):
            raise ValueError("Implementation batch specification mismatch")

    return {
        candidate.candidate_id: candidate.code
        for candidate in batch.candidates
        if candidate.status == "generated"
        and candidate.syntax_valid
        and candidate.entry_point_present
        and candidate.code.strip()
    }


def save_report(
    report: ExecutionReport,
    output_dir: Path = Path("artifacts/executions"),
) -> Path:
    """Persist an ExecutionReport as JSON and return its path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path


class ExecutionOrchestrator:
    """Executes reference and candidates against identical inputs and records evidence.

    It deliberately does not decide which implementation is correct (Module 6 does).
    """

    def __init__(self, sandbox: DockerSandbox | None = None):
        self.sandbox = sandbox or DockerSandbox()
        self.runner = FunctionRunner(self.sandbox)
        self.property_runner = PropertyRunner(self.sandbox)

    def execute_suite(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        test_suite: TestSuite,
        max_tests: int = 20,
        max_property_checks: int = 20,
    ) -> ExecutionReport:
        spec_hash = specification_hash(specification)

        if oracle.specification_hash != spec_hash:
            raise ValueError("Oracle specification mismatch")
        if test_suite.specification_hash != spec_hash:
            raise ValueError("Test suite specification mismatch")
        if oracle.status != "reviewed":
            raise ValueError("Oracle has not passed review")
        if not candidates:
            raise ValueError("No candidate implementations")
        if REFERENCE_ID in candidates:
            raise ValueError(f"'{REFERENCE_ID}' is a reserved candidate identifier")
        if max_tests < 0 or max_property_checks < 0:
            raise ValueError("Execution budgets must be non-negative")

        entry_point = specification.entry_point
        reference_code = oracle.reference.source_code
        all_implementations = {REFERENCE_ID: reference_code, **candidates}
        properties_by_id = {prop.property_id: prop for prop in oracle.properties}

        selected_tests = test_suite.test_cases[:max_tests]
        property_budget = max_property_checks
        skipped_property_checks = 0
        records: list[TestExecutionRecord] = []

        for index, test in enumerate(selected_tests, start=1):
            print(
                f"[{index}/{len(selected_tests)}] Executing {test.test_id}",
                flush=True,
            )

            reference_result = self.runner.run(reference_code, entry_point, test.inputs)

            candidate_results = {
                candidate_id: self.runner.run(source_code, entry_point, test.inputs)
                for candidate_id, source_code in candidates.items()
            }

            # Generated properties may only apply to particular input domains, so only
            # run those the test explicitly targets.
            applicable = [
                properties_by_id[property_id]
                for property_id in test.target_properties
                if property_id in properties_by_id
            ]

            property_results = {}
            cost = len(all_implementations)
            for prop in applicable:
                if property_budget < cost:
                    skipped_property_checks += cost
                    continue
                for implementation_id, source_code in all_implementations.items():
                    property_results.setdefault(implementation_id, []).append(
                        self.property_runner.run(
                            source_code, entry_point, test.inputs, prop
                        )
                    )
                property_budget -= cost

            records.append(
                TestExecutionRecord(
                    test_id=test.test_id,
                    inputs=test.inputs,
                    input_validity=test.input_validity,
                    reference=reference_result,
                    candidates=candidate_results,
                    properties=property_results,
                )
            )

        return ExecutionReport(
            specification_hash=spec_hash,
            sandbox_image=self.sandbox.image,
            execution_config=self.sandbox.config,
            candidate_ids=list(candidates),
            records=records,
            property_checks_skipped=skipped_property_checks,
        )
