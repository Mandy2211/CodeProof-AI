"""Differential testing: compare each candidate against the best available oracle."""

from backend.adversarial.comparator import OutputComparator
from backend.adversarial.corroborator import OracleCorroborator
from backend.execution.orchestrator import REFERENCE_ID
from backend.schemas.adversarial import FailureEvidence, TestEvidence
from backend.schemas.execution import ExecutionResult, TestExecutionRecord


# Results from which we can say nothing about the code itself.
_UNUSABLE = ("sandbox_error",)
# Reference outcomes that can serve as an oracle.
_USABLE_REFERENCE = ("success", "runtime_error")


class DifferentialTester:
    """Turns execution records into FailureEvidence. Never counts sandbox errors."""

    def __init__(
        self,
        comparator: OutputComparator | None = None,
        corroborator: OracleCorroborator | None = None,
    ):
        self.comparator = comparator or OutputComparator()
        self.corroborator = corroborator or OracleCorroborator()

    # ----------------------------------------------------------- comparisons

    def _against_expected(self, expected, result: ExecutionResult):
        """Compare a result with a verified expected (successful) output."""
        if result.status == "success":
            if not self.comparator.equal(expected, result.output):
                return "output_mismatch", expected, result.output, "Output differs from verified expected output"
            return None
        if result.status == "runtime_error":
            return "exception_mismatch", expected, result.error_type, "Raised an exception where a value was expected"
        return self._abnormal(result, expected)

    def _against_reference(self, reference: ExecutionResult, result: ExecutionResult):
        if reference.status == "success":
            if result.status == "success":
                if not self.comparator.equal(reference.output, result.output):
                    return "output_mismatch", reference.output, result.output, "Output differs from dynamic reference"
                return None
            if result.status == "runtime_error":
                return "exception_mismatch", reference.output, result.error_type, "Raised an exception where the reference returned a value"
            return self._abnormal(result, reference.output)

        # Reference raised an exception.
        if result.status == "success":
            return "exception_mismatch", reference.error_type, result.output, "Returned a value where the reference raised an exception"
        if result.status == "runtime_error":
            if result.error_type != reference.error_type:
                return "exception_mismatch", reference.error_type, result.error_type, "Raised a different exception type than the reference"
            return None
        return self._abnormal(result, reference.error_type)

    @staticmethod
    def _abnormal(result: ExecutionResult, expected):
        if result.status == "timeout":
            return "timeout", expected, None, "Execution exceeded the time limit"
        if result.status == "resource_limit":
            return "resource_limit", expected, None, "Execution exceeded a resource limit"
        if result.status == "serialization_error":
            return "serialization_error", expected, result.error_message, "Returned a non-JSON-serializable value"
        if result.status == "syntax_error":
            return "exception_mismatch", expected, "SyntaxError", "Implementation does not compile"
        return None

    # ---------------------------------------------------------------- record

    @staticmethod
    def property_is_reliable(record: TestExecutionRecord, property_id: str) -> bool:
        """A property only counts as an oracle where the reference itself satisfies it."""
        return any(
            result.property_id == property_id and result.status == "passed"
            for result in record.properties.get(REFERENCE_ID, [])
        )

    def is_verified_pair(
        self,
        record: TestExecutionRecord,
        candidate_id: str,
        evidence: TestEvidence | None,
    ) -> bool:
        """Whether a failure for this candidate on this test could be confirmed."""
        if evidence is None or not evidence.input_verified:
            return False
        if evidence.expected_output_verified or evidence.reference_verified:
            return True
        return any(
            result.property_id in evidence.verified_property_ids
            and self.property_is_reliable(record, result.property_id)
            for result in record.properties.get(candidate_id, [])
        )

    def compare_record(
        self,
        record: TestExecutionRecord,
        evidence: TestEvidence | None = None,
    ) -> list[FailureEvidence]:
        evidence = evidence or TestEvidence()
        failures: list[FailureEvidence] = []
        reference = record.reference

        def add(candidate_id, failure_type, expected, actual, explanation,
                property_id=None, compared_against="reference"):
            failures.append(
                FailureEvidence(
                    test_id=record.test_id,
                    candidate_id=candidate_id,
                    failure_type=failure_type,
                    confidence=self.corroborator.classify(
                        failure_type,
                        evidence,
                        property_id,
                        against_verified_expected=compared_against == "verified_expected",
                    ),
                    original_input=record.inputs,
                    expected=expected,
                    actual=actual,
                    property_id=property_id,
                    explanation=explanation,
                    compared_against=compared_against,
                )
            )

        implementations = dict(record.candidates)
        if evidence.expected_output_verified:
            # With independent ground truth we can also check the reference itself.
            implementations = {REFERENCE_ID: reference, **implementations}

        for candidate_id, result in implementations.items():
            if result.status in _UNUSABLE:
                continue

            outcome = None
            compared_against = "reference"
            if evidence.expected_output_verified:
                outcome = self._against_expected(evidence.expected_output, result)
                compared_against = "verified_expected"
            elif reference.status in _USABLE_REFERENCE:
                outcome = self._against_reference(reference, result)

            if outcome is not None:
                add(candidate_id, *outcome, compared_against=compared_against)

            if (
                candidate_id != REFERENCE_ID
                and result.status == "success"
                and result.input_mutated
                and (evidence.no_mutation_required or reference.input_mutated is False)
            ):
                add(candidate_id, "input_mutation", False, True,
                    "Implementation modified its input arguments")

            for prop in record.properties.get(candidate_id, []):
                if prop.status != "failed" or candidate_id == REFERENCE_ID:
                    continue
                if self.property_is_reliable(record, prop.property_id):
                    add(candidate_id, "property_violation", True, False,
                        "Behavioural property failed (reference satisfies it)",
                        prop.property_id, "property")
                else:
                    failures.append(
                        FailureEvidence(
                            test_id=record.test_id,
                            candidate_id=candidate_id,
                            failure_type="property_violation",
                            confidence="inconclusive",
                            original_input=record.inputs,
                            expected=True,
                            actual=False,
                            property_id=prop.property_id,
                            explanation="Property failed, but the reference does not satisfy it either",
                            compared_against="property",
                        )
                    )

        return failures

    def analyze(
        self,
        records: list[TestExecutionRecord],
        evidence_by_test: dict[str, TestEvidence] | None = None,
    ) -> list[FailureEvidence]:
        evidence_by_test = evidence_by_test or {}
        failures: list[FailureEvidence] = []
        for record in records:
            failures.extend(self.compare_record(record, evidence_by_test.get(record.test_id)))
        return failures
