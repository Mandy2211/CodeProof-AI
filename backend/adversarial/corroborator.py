"""Oracle corroboration: decide how much a disagreement actually proves.

Evidence hierarchy (qualitative, strongest first):
1. Explicit user-provided expected result
2. Independently reviewed behavioural property (that the reference also satisfies)
3. Independently verified reference result
4. LLM-generated reference result          -> provisional ("suspected")
5. Majority agreement among LLMs           -> signal only, never proof
"""

import json
from typing import Any

from backend.schemas.adversarial import TestEvidence
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


def canonical_inputs(inputs: dict[str, Any]) -> str:
    return json.dumps(inputs, sort_keys=True, default=repr)


class OracleCorroborator:
    """Maps a failure type plus available evidence to confirmed/suspected/inconclusive."""

    def classify(
        self,
        failure_type: str,
        evidence: TestEvidence,
        property_id: str | None = None,
        against_verified_expected: bool = False,
    ) -> str:
        # Without a verified input we cannot tell a bug from undefined behaviour.
        if not evidence.input_verified:
            return "inconclusive"

        if failure_type == "property_violation":
            if property_id is not None and property_id in evidence.verified_property_ids:
                return "confirmed"
            return "suspected"

        if failure_type == "input_mutation":
            return "confirmed" if evidence.no_mutation_required else "suspected"

        if failure_type in ("timeout", "resource_limit"):
            return "confirmed" if evidence.timeout_is_requirement else "suspected"

        # output_mismatch, exception_mismatch, serialization_error
        if against_verified_expected and evidence.expected_output_verified:
            return "confirmed"
        if evidence.reference_verified:
            return "confirmed"
        return "suspected"


class EvidenceBuilder:
    """Derives TestEvidence from artifacts without trusting the generated reference.

    - Inputs Module 4 marked ``valid`` count as verified inputs.
    - User-provided examples (spec or suite) give verified expected outputs.
    - Properties of a ``reviewed`` oracle count as independently reviewed; the
      differential tester additionally requires the reference to satisfy them.
    """

    def __init__(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        test_suite: TestSuite,
        no_mutation_required: bool = False,
        overrides: dict[str, TestEvidence] | None = None,
    ):
        self.no_mutation_required = no_mutation_required
        self.overrides = overrides or {}
        self.reviewed_property_ids = (
            {prop.property_id for prop in oracle.properties}
            if oracle.status == "reviewed"
            else set()
        )

        self.user_examples: dict[str, Any] = {}
        for example in specification.examples:
            if example.source == "user_provided":
                self.user_examples[canonical_inputs(example.inputs)] = (
                    example.expected_output
                )
        for case in test_suite.test_cases:
            if case.expectation_source == "user_provided" and case.expected_output_known:
                self.user_examples[canonical_inputs(case.inputs)] = case.expected_output

    def for_input(
        self,
        test_id: str,
        inputs: dict[str, Any],
        input_validity: str,
    ) -> TestEvidence:
        if test_id in self.overrides:
            return self.overrides[test_id]

        key = canonical_inputs(inputs)
        if key in self.user_examples:
            return TestEvidence(
                input_verified=True,
                expected_output_verified=True,
                expected_output=self.user_examples[key],
                no_mutation_required=self.no_mutation_required,
                verified_property_ids=set(self.reviewed_property_ids),
                source="user_provided_example",
            )

        verified = input_validity == "valid"
        return TestEvidence(
            input_verified=verified,
            no_mutation_required=self.no_mutation_required,
            verified_property_ids=set(self.reviewed_property_ids) if verified else set(),
            source="module4_valid_input" if verified else "unverified_input",
        )
