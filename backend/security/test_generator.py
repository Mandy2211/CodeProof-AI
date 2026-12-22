"""Requirement-aware security test generation with independent expectation validation.

Integration adapter over existing modules: the LLM proposes inputs and outcomes from the
specification text; expectations are then validated against user-provided examples
(independently_validated) or the Module 3 reference (corroborated). Anything else stays
unresolved and can never produce a confirmed finding. Module 3 security properties are
reused as executable checks, kept only where the reference itself passes them.
"""

import json
from typing import Any

from pydantic import ValidationError

from backend.adversarial.comparator import OutputComparator
from backend.config import get_fallback_models, get_test_model, normalize_model_name
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.llm.client import LLMClient
from backend.schemas.oracle import OracleBundle, OracleProperty
from backend.schemas.security import SecurityTestBatch, SecurityTestCase, SecurityTestSuite, ThreatModel
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.security.prompts import SECURITY_TEST_PROMPT, build_security_test_prompt
from backend.security.threat_model import spec_hash
from backend.testing.validator import TestValidator


def _key(inputs: dict[str, Any]) -> str:
    return json.dumps(inputs, sort_keys=True, default=str)


class SecurityTestGenerator:
    """One LLM call per specification."""

    def __init__(self, model: str | None = None, client: LLMClient | None = None,
                 fallback_models: list[str] | None = None):
        if client is not None:
            self.client = client
            self.model = getattr(client, "model", model or "custom")
        else:
            self.model = normalize_model_name(model) if model is not None else get_test_model()
            self.client = LLMClient(
                model=self.model,
                fallback_models=fallback_models if fallback_models is not None else get_fallback_models(self.model),
                max_tokens=4096,
            )

    def propose(self, specification: SoftwareSpecification, threat_model: ThreatModel,
                test_suite: TestSuite, count: int) -> list[SecurityTestBatch.Item]:
        prompt = build_security_test_prompt(specification, threat_model, test_suite.input_domains, count)
        response = self.client.generate_json(SECURITY_TEST_PROMPT, prompt)
        try:
            return SecurityTestBatch.model_validate(response).tests[:count]
        except ValidationError as error:
            raise ValueError(f"Security test response failed validation: {error}") from error


def generate_validated_security_tests(
    specification: SoftwareSpecification,
    threat_model: ThreatModel,
    oracle: OracleBundle,
    test_suite: TestSuite,
    sandbox: DockerSandbox,
    comparator: OutputComparator,
    generator: SecurityTestGenerator | None = None,
    max_llm_tests: int = 12,
    max_property_inputs: int = 6,
) -> SecurityTestSuite:
    suite = SecurityTestSuite(specification_hash=spec_hash(specification))
    runner = FunctionRunner(sandbox)
    property_runner = PropertyRunner(sandbox)
    validator = TestValidator()
    reference = oracle.reference.source_code
    entry = specification.entry_point
    properties = {prop.property_id: prop for prop in threat_model.security_properties}
    parameter_names = {p.name for p in specification.parameters}
    required = {p.name for p in specification.parameters if p.required}
    user_examples = {
        _key(example.inputs): example for example in specification.examples if example.source == "user_provided"
    }
    seen: set[tuple[str, str]] = set()

    # 1. LLM-proposed tests for dynamic properties, validated independently.
    dynamic_ids = [pid for pid, prop in properties.items()
                   if prop.verification_method == "dynamic_test" and not pid.startswith("ORC-")]
    if generator is not None and dynamic_ids:
        try:
            items = generator.propose(specification, threat_model, test_suite, max_llm_tests)
            suite.generation_model = getattr(generator.client, "last_model_used", None) or generator.model
        except Exception as error:  # LLM failure must not stop the evaluation
            items = []
            suite.warnings.append(f"Security test generation failed: {error}")
        for index, item in enumerate(items, start=1):
            prop = properties.get(item.property_id)
            if prop is None or prop.verification_method != "dynamic_test":
                suite.rejected.append(f"test {index}: unknown or non-dynamic property {item.property_id}")
                continue
            if not set(item.inputs) <= parameter_names or not required <= set(item.inputs):
                suite.rejected.append(f"test {index}: parameter names do not match the specification")
                continue
            try:
                json.dumps(item.inputs, allow_nan=False)
            except (TypeError, ValueError):
                suite.rejected.append(f"test {index}: inputs are not JSON-serializable")
                continue
            if (item.property_id, _key(item.inputs)) in seen:
                continue
            seen.add((item.property_id, _key(item.inputs)))
            suite.tests.append(_validate_expectation(
                f"ST{index:03d}", item, prop.severity, reference, entry, runner, comparator,
                user_examples, validator.validate_inputs(item.inputs, test_suite.input_domains)
                if set(item.inputs) == set(test_suite.input_domains) else None,
            ))

    # 2. Module 3 security properties as executable checks.
    oracle_props = [prop for prop in oracle.properties if f"ORC-{prop.property_id}" in properties]
    if oracle_props:
        inputs_pool: list[dict[str, Any]] = []
        keys: set[str] = set()
        for test in suite.tests:
            if _key(test.inputs) not in keys:
                keys.add(_key(test.inputs))
                inputs_pool.append(test.inputs)
        for case in test_suite.test_cases:
            if case.input_validity == "valid" and _key(case.inputs) not in keys:
                keys.add(_key(case.inputs))
                inputs_pool.append(case.inputs)
        for prop in oracle_props:
            pid = f"ORC-{prop.property_id}"
            for n, inputs in enumerate(inputs_pool[:max_property_inputs], start=1):
                result = property_runner.run(reference, entry, inputs, prop)
                if oracle.status != "reviewed":
                    status, source = "unresolved", "oracle not reviewed"
                elif result.status == "passed":
                    status, source = "corroborated", "reviewed oracle property; reference passes"
                else:
                    status, source = "unresolved", f"reference does not pass the property ({result.status})"
                suite.tests.append(SecurityTestCase(
                    test_id=f"{pid}-{n:02d}", property_id=pid, inputs=inputs,
                    check_code=prop.assertion_code, expectation_status=status, expectation_source=source,
                    severity=properties[pid].severity, description=prop.description,
                ))
    return suite


def _validate_expectation(test_id, item, severity, reference, entry, runner, comparator,
                          user_examples, in_domain) -> SecurityTestCase:
    base = dict(test_id=test_id, property_id=item.property_id, inputs=item.inputs,
                severity=severity, description=item.description, input_in_domain=in_domain)
    example = user_examples.get(_key(item.inputs))
    if example is not None:
        return SecurityTestCase(**base, expected_output=example.expected_output, expect_exception=False,
                                expectation_status="independently_validated",
                                expectation_source="user-provided example")

    ref = runner.run(reference, entry, item.inputs)
    if item.expect_exception:
        if ref.status == "runtime_error":
            return SecurityTestCase(**base, expect_exception=True, expectation_status="corroborated",
                                    expectation_source=f"specification-derived; reference also raises {ref.error_type}")
        return SecurityTestCase(**base, expect_exception=True, expectation_status="unresolved",
                                expectation_source=f"reference did not raise (status {ref.status})")
    if ref.status == "success" and comparator.equal(item.expected_output, ref.output):
        return SecurityTestCase(**base, expected_output=item.expected_output, expectation_status="corroborated",
                                expectation_source="specification-derived; reference agrees")
    return SecurityTestCase(**base, expected_output=item.expected_output, expectation_status="unresolved",
                            expectation_source=f"reference disagrees or failed (status {ref.status})")


def to_oracle_property(test: SecurityTestCase) -> OracleProperty:
    return OracleProperty(property_id=test.property_id, description=test.description,
                          requirement=test.description or test.property_id, category="security",
                          assertion_code=test.check_code or "")
