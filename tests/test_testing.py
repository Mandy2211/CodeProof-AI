"""Automated unit tests for Module 4: Dynamic Test Case & Adversarial Input Generation."""

import hashlib
import math
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError

from backend.config import (
    get_random_test_count,
    get_test_model,
    get_test_seed,
)
from backend.llm.client import LLMClient
from backend.schemas.oracle import (
    OracleBundle,
    OracleProperty,
    OracleReview,
    ReferenceImplementation,
)
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import (
    GeneratedTestCase,
    InputDomain,
    TestPlan as PlanSchema,
    TestSuite as SuiteSchema,
)
from backend.testing.boundary import BoundaryGenerator
from backend.testing.builder import TestSuiteBuilder as SuiteBuilder
from backend.testing.planner import TestPlanner as Planner
from backend.testing.prompts import TEST_PLANNING_PROMPT, build_test_planning_prompt
from backend.testing.strategies import RandomInputGenerator
from backend.testing.validator import TestValidator
from demo_tests import build_test_suite_from_objects


validator = TestValidator()


def _sample_spec(**overrides) -> SoftwareSpecification:
    data = {
        "title": "Calculate Invoice",
        "original_requirement": (
            "Implement calculate_invoice(price, quantity, discount) returning "
            "float(price * quantity * (100 - discount) / 100)."
        ),
        "description": "Compute invoice total after discount.",
        "task_type": "business_logic",
        "language": "python",
        "entry_point": "calculate_invoice",
        "parameters": [
            {
                "name": "price",
                "data_type": "int",
                "description": "Unit price (>= 0)",
                "required": True,
            },
            {
                "name": "quantity",
                "data_type": "int",
                "description": "Quantity (>= 0)",
                "required": True,
            },
            {
                "name": "discount",
                "data_type": "int",
                "description": "Discount percentage (0..100)",
                "required": True,
            },
        ],
        "return_type": "float",
        "return_description": "Discounted invoice total.",
        "functional_requirements": [
            "Return float(price * quantity * (100 - discount) / 100)"
        ],
        "constraints": ["price >= 0", "quantity >= 0", "0 <= discount <= 100"],
        "security_requirements": [],
        "behavioural_properties": [],
        "examples": [],
        "allowed_dependencies": [],
        "assumptions": [],
        "unresolved_requirements": [],
        "execution_type": "pure_function",
    }
    data.update(overrides)
    return SoftwareSpecification.model_validate(data)


def _sample_oracle(spec: SoftwareSpecification, status: str = "reviewed") -> OracleBundle:
    spec_hash = hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()
    return OracleBundle(
        specification_hash=spec_hash,
        reference_model="groq/openai/gpt-oss-120b",
        property_model="groq/openai/gpt-oss-120b",
        reviewer_model="gemini/gemini-3.5-flash-lite",
        reference=ReferenceImplementation(
            source_code="def calculate_invoice(price, quantity, discount):\n    return float(price * quantity * (100 - discount) / 100)",
            explanation="Direct formula",
        ),
        properties=[
            OracleProperty(
                property_id="P001",
                description="Zero discount returns subtotal",
                requirement="discount == 0 boundary",
                category="boundary",
                assertion_code="def check(candidate, inputs): return True",
            )
        ],
        review=OracleReview(verdict="acceptable"),
        status=status,
    )


# --- Required 8 core tests from Module 4 Section 16 ---


def test_integer_generation():
    domains = {"x": InputDomain(data_type="integer", min_value=1, max_value=100)}
    generator = RandomInputGenerator()
    inputs = generator.generate(domains, count=20, seed=42)
    assert inputs
    assert all(validator.validate_inputs(x, domains) for x in inputs)


def test_string_validation():
    domain = InputDomain(data_type="string", min_size=2, max_size=5, alphabet="abc")
    assert validator.matches_domain("abc", domain)
    assert not validator.matches_domain("xyz", domain)
    assert not validator.matches_domain("", domain)


def test_nested_object_generation():
    domains = {
        "employees": InputDomain(
            data_type="list",
            max_size=5,
            items=InputDomain(
                data_type="object",
                fields={
                    "id": InputDomain(data_type="integer", min_value=1, max_value=100),
                    "salary": InputDomain(
                        data_type="float", min_value=0, max_value=100000
                    ),
                },
            ),
        )
    }
    generator = RandomInputGenerator()
    inputs = generator.generate(domains, count=20, seed=42)
    assert inputs
    assert all(validator.validate_inputs(x, domains) for x in inputs)


def test_boundary_values():
    domain = InputDomain(data_type="integer", min_value=1, max_value=100)
    generator = BoundaryGenerator()
    values = generator.values(domain)
    assert 1 in values
    assert 100 in values
    assert 2 in values
    assert 99 in values
    assert 0 not in values


def test_reproducibility():
    domains = {"x": InputDomain(data_type="integer", min_value=0, max_value=10000)}
    generator = RandomInputGenerator()
    first = generator.generate(domains, count=20, seed=42)
    second = generator.generate(domains, count=20, seed=42)
    assert first == second


def test_wrong_parameter():
    domains = {"x": InputDomain(data_type="integer")}
    assert not validator.validate_inputs({"y": 10}, domains)


def test_boolean_not_integer():
    domain = InputDomain(data_type="integer")
    assert not validator.matches_domain(True, domain)


def test_deduplication():
    case = GeneratedTestCase(
        test_id="TC1",
        inputs={"x": 10},
        category="normal",
        description="Example",
    )
    duplicate = case.model_copy(update={"test_id": "TC2"})
    result = validator.deduplicate([case, duplicate])
    assert len(result) == 1


# --- Extended Module 4 tests ---


class TestInputDomainAndValidatorExtended:
    def test_invalid_domains_rejected(self):
        with pytest.raises(ValidationError, match="Invalid size range"):
            InputDomain(data_type="string", min_size=5, max_size=2)
        with pytest.raises(ValidationError, match="Invalid numeric range"):
            InputDomain(data_type="integer", min_value=10, max_value=5)
        with pytest.raises(ValidationError, match="List requires item domain"):
            InputDomain(data_type="list")
        with pytest.raises(ValidationError, match="Enum requires choices"):
            InputDomain(data_type="enum")
        with pytest.raises(ValidationError, match="Integer bounds required"):
            InputDomain(data_type="integer", min_value=1.5)
        with pytest.raises(ValidationError, match="Empty alphabet"):
            InputDomain(data_type="string", alphabet="")
        with pytest.raises(ValidationError, match="Numeric bounds must be finite"):
            InputDomain(data_type="float", max_value=float("inf"))

    def test_float_rejects_bool_and_non_finite(self):
        domain = InputDomain(data_type="float", min_value=0.0, max_value=10.0)
        assert validator.matches_domain(5.5, domain)
        assert validator.matches_domain(5, domain)
        assert not validator.matches_domain(True, domain)
        assert not validator.matches_domain(float("nan"), domain)
        assert not validator.matches_domain(float("inf"), domain)

    def test_deduplication_handles_nan_and_distinguishes_int_from_bool(self):
        case_int = GeneratedTestCase(
            test_id="TC1",
            inputs={"x": 1},
            category="normal",
            description="int",
        )
        case_bool = GeneratedTestCase(
            test_id="TC2",
            inputs={"x": True},
            category="invalid",
            description="bool",
        )
        case_nan = GeneratedTestCase(
            test_id="TC3",
            inputs={"x": math.nan},
            category="adversarial",
            description="nan",
        )
        result = validator.deduplicate([case_int, case_bool, case_nan, case_nan])
        assert len(result) == 3

    def test_boundary_generator_handles_float_and_unhashable_enum(self):
        f_vals = BoundaryGenerator().values(
            InputDomain(data_type="float", min_value=0.0, max_value=1.0)
        )
        assert 0.0 in f_vals
        assert 1.0 in f_vals

        e_vals = BoundaryGenerator().values(
            InputDomain(data_type="enum", choices=[{"a": 1}, {"b": 2}, {"c": 3}])
        )
        assert e_vals == [{"a": 1}, {"c": 3}]


class TestPlannerAndPromptIsolation:
    def test_prompt_excludes_reference_source_code(self):
        spec = _sample_spec()
        oracle = _sample_oracle(spec)
        prompt = build_test_planning_prompt(spec, oracle)
        assert "P001" in prompt
        assert "source_code" not in prompt
        assert "Direct formula" not in prompt
        assert "Do not generate implementation code." in TEST_PLANNING_PROMPT

    def test_planner_enforces_provenance_and_retries_schema(self):
        spec = _sample_spec()
        oracle = _sample_oracle(spec)
        mock_client = MagicMock(spec=LLMClient)
        mock_client.model = "groq/openai/gpt-oss-120b"
        mock_client.last_model_used = "groq/openai/gpt-oss-120b"
        mock_client.generate_json.side_effect = [
            {"input_domains": {}},  # missing targeted_tests
            {
                "input_domains": {
                    "price": {"data_type": "integer", "min_value": 0, "max_value": 1000},
                    "quantity": {"data_type": "integer", "min_value": 0, "max_value": 100},
                    "discount": {"data_type": "integer", "min_value": 0, "max_value": 100},
                },
                "targeted_tests": [
                    {
                        "test_id": "T1",
                        "inputs": {"price": 100, "quantity": 2, "discount": 50},
                        "category": "normal",
                        "description": "Half off",
                        "expected_output": 100.0,
                        "expected_output_known": True,
                        "expectation_source": "user_provided",  # should be downgraded
                        "generation_source": "user_example",  # should be forced to 'llm'
                    },
                    {
                        "test_id": "T2",
                        "inputs": {"price": 10, "quantity": 3, "discount": 15},
                        "category": "adversarial",
                        "description": "Unknown output",
                        "expected_output_known": False,
                        "expectation_source": "user_provided",
                    },
                ],
                "cross_parameter_constraints": [],
                "potential_failure_modes": ["Off-by-one on discount=100"],
                "limitations": [],
            },
        ]

        planner = Planner(client=mock_client, max_schema_retries=1)
        plan = planner.generate(spec, oracle)

        assert mock_client.generate_json.call_count == 2
        assert plan.targeted_tests[0].generation_source == "llm"
        assert plan.targeted_tests[0].expectation_source == "llm_inferred"
        assert plan.targeted_tests[1].expectation_source == "oracle_pending"


class TestTestSuiteBuilderAndPersistence:
    def _mock_planner(self, plan: PlanSchema) -> Planner:
        planner = MagicMock(spec=Planner)
        planner.model = "groq/openai/gpt-oss-120b"
        planner.last_model_used = "groq/openai/gpt-oss-120b"
        planner.generate.return_value = plan
        return planner

    def test_builder_rejects_mismatched_unreviewed_or_ambiguous_inputs(self):
        spec = _sample_spec()
        oracle = _sample_oracle(spec, status="reviewed")
        planner = self._mock_planner(
            PlanSchema(input_domains={}, targeted_tests=[])
        )
        builder = SuiteBuilder(planner=planner)

        bad_oracle = oracle.model_copy(update={"specification_hash": "deadbeef"})
        with pytest.raises(ValueError, match="mismatch"):
            builder.build(spec, bad_oracle)

        unreviewed = oracle.model_copy(update={"status": "uncertain"})
        with pytest.raises(ValueError, match="requires review"):
            builder.build(spec, unreviewed)

        ambig_spec = _sample_spec(unresolved_requirements=["Rounding mode?"])
        ambig_oracle = _sample_oracle(ambig_spec, status="reviewed")
        with pytest.raises(ValueError, match="ambiguities"):
            builder.build(ambig_spec, ambig_oracle)

    def test_builder_generates_deduplicated_suite_and_saves_artifact(self, tmp_path: Path):
        spec = _sample_spec()
        oracle = _sample_oracle(spec)
        plan = PlanSchema(
            input_domains={
                "price": InputDomain(data_type="integer", min_value=0, max_value=1000),
                "quantity": InputDomain(data_type="integer", min_value=0, max_value=50),
                "discount": InputDomain(data_type="integer", min_value=0, max_value=100),
            },
            targeted_tests=[
                GeneratedTestCase(
                    test_id="T1",
                    inputs={"price": 100, "quantity": 2, "discount": 0},
                    category="boundary",
                    description="Zero discount",
                    expected_output=200.0,
                    expected_output_known=True,
                    expectation_source="llm_inferred",
                    input_validity="valid",
                ),
                GeneratedTestCase(
                    test_id="T2",
                    inputs={"price": -5, "quantity": 1, "discount": 0},
                    category="invalid",
                    description="Negative price",
                    input_validity="invalid",
                ),
                GeneratedTestCase(
                    test_id="T3",
                    inputs={"price": 5000, "quantity": 1, "discount": 0},
                    category="adversarial",
                    description="Above domain max",
                    input_validity="valid",
                ),
                GeneratedTestCase(
                    test_id="T4",
                    inputs={"wrong_key": 1},
                    category="normal",
                    description="Mismatch skipped",
                ),
            ],
            cross_parameter_constraints=["price * quantity <= 100000"],
            potential_failure_modes=["Integer division truncation"],
        )

        builder = SuiteBuilder(planner=self._mock_planner(plan))
        suite, out_path = build_test_suite_from_objects(
            spec,
            oracle,
            output_dir=tmp_path,
            builder=builder,
            random_count=15,
            seed=42,
        )

        assert out_path.exists()
        reloaded = SuiteSchema.model_validate_json(out_path.read_text(encoding="utf-8"))
        assert reloaded == suite
        assert reloaded.seed == 42
        assert reloaded.hypothesis_version != ""
        assert reloaded.test_cases[0].test_id == "TC_0001"
        assert all(c.input_validity == "uncertain" for c in reloaded.test_cases)
        assert any("parameter mismatch" in w for w in reloaded.validation_warnings)
        assert any("outside generated domain" in w for w in reloaded.validation_warnings)
        assert any("Cross-parameter constraints" in w for w in reloaded.validation_warnings)

    def test_builder_synthesizes_boundary_baseline_when_random_count_zero(self):
        spec = _sample_spec()
        oracle = _sample_oracle(spec)
        plan = PlanSchema(
            input_domains={
                "price": InputDomain(data_type="integer", min_value=0, max_value=10),
                "quantity": InputDomain(data_type="integer", min_value=1, max_value=5),
                "discount": InputDomain(data_type="integer", min_value=0, max_value=100),
            },
            targeted_tests=[],
        )
        builder = SuiteBuilder(planner=self._mock_planner(plan))
        suite = builder.build(spec, oracle, random_count=0, seed=42)
        assert suite.test_cases
        assert all(c.generation_source == "boundary_engine" for c in suite.test_cases)

    def test_test_config_defaults_and_overrides(self, monkeypatch):
        monkeypatch.setenv("SPEC_MODEL", "groq/openai/gpt-oss-120b")
        monkeypatch.delenv("TEST_MODEL", raising=False)
        monkeypatch.delenv("TEST_SEED", raising=False)
        monkeypatch.delenv("RANDOM_TEST_COUNT", raising=False)

        assert get_test_model() == "groq/openai/gpt-oss-120b"
        assert get_test_seed() == 42
        assert get_random_test_count() == 100

        monkeypatch.setenv("TEST_MODEL", "gemini/gemini-3.5-flash-lite")
        monkeypatch.setenv("TEST_SEED", "7")
        monkeypatch.setenv("RANDOM_TEST_COUNT", "50")
        assert get_test_model() == "gemini/gemini-3.5-flash-lite"
        assert get_test_seed() == 7
        assert get_random_test_count() == 50
