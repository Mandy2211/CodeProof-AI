"""Builds the regression suite dynamically from Modules 1, 4, 5 and 6 (no fixed benchmarks)."""

import json
from dataclasses import dataclass, field
from typing import Any

from backend.adversarial.mutator import InputMutator
from backend.execution.orchestrator import REFERENCE_ID
from backend.schemas.adversarial import AdversarialReport
from backend.schemas.execution import ExecutionReport, ExecutionResult, PropertyResult
from backend.schemas.simplification import RegressionTest
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.testing.validator import TestValidator


def input_key(inputs: dict[str, Any]) -> str:
    return json.dumps(inputs, sort_keys=True, default=repr)


@dataclass
class RegressionContext:
    """The suite plus every already-observed result, so nothing is executed twice."""

    tests: list[RegressionTest]
    # implementation id (candidate or __reference__) -> input key -> result
    known_results: dict[str, dict[str, ExecutionResult]] = field(default_factory=dict)
    # candidate id -> list of (inputs, property result of the ORIGINAL candidate)
    property_history: dict[str, list[tuple[dict[str, Any], PropertyResult]]] = field(
        default_factory=dict
    )

    @property
    def holdout_size(self) -> int:
        return sum(test.holdout for test in self.tests)


def build_regression_suite(
    specification: SoftwareSpecification,
    test_suite: TestSuite,
    execution_report: ExecutionReport,
    adversarial_report: AdversarialReport | None = None,
    max_tests: int = 40,
    holdout_count: int = 10,
    seed: int = 7,
) -> RegressionContext:
    """Priority: user examples > counterexamples > baseline > adversarial; plus holdout.

    Holdout inputs come from Module 4 tests that were never executed (and therefore never
    shown to anyone), topped up with fresh domain-valid mutations.
    """
    seen: set[str] = set()
    regular: list[RegressionTest] = []

    def add(bucket: list, test_id: str, inputs: dict, source: str, holdout=False) -> None:
        key = input_key(inputs)
        if key in seen:
            return
        seen.add(key)
        bucket.append(RegressionTest(test_id=test_id, inputs=inputs, source=source, holdout=holdout))

    for index, example in enumerate(specification.examples, start=1):
        if example.source == "user_provided":
            add(regular, f"UX_{index:03d}", example.inputs, "user_example")

    records = list(execution_report.records)
    adaptive_ids: set[str] = set()
    if adversarial_report is not None:
        counter = 0
        for failure in adversarial_report.run.failures:
            for inputs in (failure.minimized_input, failure.original_input):
                if inputs is not None:
                    counter += 1
                    add(regular, f"CX_{counter:03d}", inputs, "counterexample")
        adaptive_ids = set(adversarial_report.run.adaptive_test_ids)
        known = {record.test_id for record in records}
        records += [r for r in adversarial_report.run.records if r.test_id not in known]

    for record in records:
        source = "adversarial" if record.test_id in adaptive_ids else "baseline"
        add(regular, record.test_id, record.inputs, source)

    holdout: list[RegressionTest] = []
    for case in test_suite.test_cases:
        if len(holdout) >= holdout_count:
            break
        add(holdout, f"HO_{case.test_id}", case.inputs, "holdout", holdout=True)

    if len(holdout) < holdout_count:
        validator, mutator = TestValidator(), InputMutator(seed)
        seeds = [
            case.inputs for case in test_suite.test_cases
            if validator.validate_inputs(case.inputs, test_suite.input_domains)
        ]
        attempts = 0
        while seeds and len(holdout) < holdout_count and attempts < holdout_count * 30:
            attempts += 1
            mutated = mutator.mutate_inputs(mutator.rng.choice(seeds))
            if validator.validate_inputs(mutated, test_suite.input_domains):
                add(holdout, f"HO_M{attempts:03d}", mutated, "holdout", holdout=True)

    tests = regular[: max(0, max_tests - len(holdout))] + holdout

    context = RegressionContext(tests=tests)
    for record in records:
        key = input_key(record.inputs)
        context.known_results.setdefault(REFERENCE_ID, {})[key] = record.reference
        for candidate_id, result in record.candidates.items():
            context.known_results.setdefault(candidate_id, {})[key] = result
            for prop in record.properties.get(candidate_id, []):
                context.property_history.setdefault(candidate_id, []).append(
                    (record.inputs, prop)
                )
    return context
