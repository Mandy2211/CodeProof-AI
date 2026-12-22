"""Runs validated security tests on one implementation inside the sandbox."""

import uuid

from backend.adversarial.comparator import OutputComparator
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.schemas.security import DynamicTestOutcome, SecurityFinding, SecurityProperty, SecurityTestCase
from backend.security.test_generator import to_oracle_property

_INCONCLUSIVE = ("timeout", "resource_limit", "sandbox_error", "serialization_error", "syntax_error")


class DynamicSecurityTester:
    def __init__(self, sandbox: DockerSandbox, comparator: OutputComparator):
        self.runner = FunctionRunner(sandbox)
        self.property_runner = PropertyRunner(sandbox)
        self.comparator = comparator

    def run_test(self, source_code: str, entry_point: str, test: SecurityTestCase) -> DynamicTestOutcome:
        base = dict(test_id=test.test_id, property_id=test.property_id)
        if test.expectation_status == "unresolved":
            return DynamicTestOutcome(**base, outcome="unvalidated", detail=test.expectation_source)

        if test.check_code:
            result = self.property_runner.run(source_code, entry_point, test.inputs, to_oracle_property(test))
            if result.status == "passed":
                return DynamicTestOutcome(**base, outcome="passed")
            if result.status == "failed":
                return DynamicTestOutcome(**base, outcome="failed", actual=False, detail="security property check returned False")
            return DynamicTestOutcome(**base, outcome="inconclusive",
                                      detail=f"property check error: {result.execution.status} {result.execution.error_type or ''}".strip())

        result = self.runner.run(source_code, entry_point, test.inputs)
        if result.status in _INCONCLUSIVE:
            return DynamicTestOutcome(**base, outcome="inconclusive", detail=result.status)
        if test.expect_exception:
            if result.status == "runtime_error":
                return DynamicTestOutcome(**base, outcome="passed", actual=f"raised {result.error_type}")
            return DynamicTestOutcome(**base, outcome="failed", actual=result.output,
                                      detail="input that must be rejected was accepted")
        if result.status == "runtime_error":
            # MVP policy: an unexpected exception is a functional matter (Module 6), not a security violation.
            return DynamicTestOutcome(**base, outcome="inconclusive", actual=f"raised {result.error_type}",
                                      detail="raised where a value was expected")
        if self.comparator.equal(test.expected_output, result.output):
            return DynamicTestOutcome(**base, outcome="passed", actual=result.output)
        return DynamicTestOutcome(**base, outcome="failed", actual=result.output, detail="output differs from validated expectation")

    def run(self, candidate_id: str, source_code: str, entry_point: str, tests: list[SecurityTestCase],
            properties: dict[str, SecurityProperty]) -> tuple[list[DynamicTestOutcome], list[SecurityFinding]]:
        outcomes: list[DynamicTestOutcome] = []
        findings: list[SecurityFinding] = []
        for test in tests:
            outcome = self.run_test(source_code, entry_point, test)
            outcomes.append(outcome)
            if outcome.outcome != "failed":
                continue
            prop = properties.get(test.property_id)
            explicit = prop is not None and prop.origin == "explicit_requirement"
            findings.append(SecurityFinding(
                finding_id=uuid.uuid4().hex, candidate_id=candidate_id, rule_id=test.property_id,
                category="security_property_violation", severity=test.severity, confidence="high",
                # Inferred expectations must be validated against the intended policy before they gate.
                status="confirmed" if explicit else "suspected",
                description=(prop.description if prop else test.description) or test.description,
                source="dynamic_security_test", property_id=test.property_id,
                evidence={
                    "test_id": test.test_id, "inputs": test.inputs,
                    "expected": "an exception (input must be rejected)" if test.expect_exception else
                                ("check(candidate, inputs) is True" if test.check_code else test.expected_output),
                    "actual": outcome.actual, "expectation_status": test.expectation_status,
                    "expectation_source": test.expectation_source,
                    "origin": prop.origin if prop else "unknown",
                },
            ))
        return outcomes, findings
