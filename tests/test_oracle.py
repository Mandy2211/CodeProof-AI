"""Automated unit tests for Module 3: Dynamic Reference Oracle Generation."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.config import (
    DEFAULT_GEMINI_MODEL,
    get_property_model,
    get_reference_model,
    get_reviewer_model,
)
from backend.llm.client import LLMClient
from backend.oracle.builder import OracleBuilder
from backend.oracle.property_generator import PropertyGenerator
from backend.oracle.reference_generator import ReferenceGenerator
from backend.oracle.reviewer import OracleReviewer
from backend.oracle.validator import OracleValidator
from backend.schemas.oracle import (
    OracleBundle,
    OracleProperty,
    OracleReview,
    ReferenceImplementation,
)
from backend.schemas.specification import SoftwareSpecification
from demo_oracle import build_oracle_from_spec


validator = OracleValidator()


def make_spec():
    return SimpleNamespace(
        entry_point="solve",
        parameters=[SimpleNamespace(name="x")],
    )


def _full_spec(**overrides) -> SoftwareSpecification:
    data = {
        "title": "Calculate Invoice",
        "original_requirement": (
            "Implement a function calculate_invoice(price, quantity, discount) that returns "
            "price multiplied by quantity after applying a percentage discount. Inputs are "
            "nonnegative integers and discount is between 0 and 100. Return the exact amount as a float."
        ),
        "description": "Compute discounted invoice total as a float.",
        "task_type": "business_logic",
        "language": "python",
        "entry_point": "calculate_invoice",
        "parameters": [
            {
                "name": "price",
                "data_type": "int",
                "description": "Nonnegative unit price",
                "required": True,
            },
            {
                "name": "quantity",
                "data_type": "int",
                "description": "Nonnegative item quantity",
                "required": True,
            },
            {
                "name": "discount",
                "data_type": "int",
                "description": "Percentage discount from 0 to 100",
                "required": True,
            },
        ],
        "return_type": "float",
        "return_description": "Discounted total as float.",
        "functional_requirements": [
            "Return float(price * quantity * (100 - discount) / 100)"
        ],
        "constraints": [
            "price >= 0",
            "quantity >= 0",
            "0 <= discount <= 100",
        ],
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


# --- Required 7 core tests from Module 3 Step 12 ---


def test_valid_reference():
    reference = ReferenceImplementation(
        source_code="def solve(x): return x",
        explanation="Identity function",
    )
    assert validator.validate_reference(reference, make_spec()) == []


def test_invalid_syntax():
    reference = ReferenceImplementation(
        source_code="def solve(x",
        explanation="Invalid code",
    )
    assert validator.validate_reference(reference, make_spec())


def test_wrong_entry_point():
    reference = ReferenceImplementation(
        source_code="def wrong(x): return x",
        explanation="Wrong function",
    )
    assert validator.validate_reference(reference, make_spec())


def test_wrong_parameters():
    reference = ReferenceImplementation(
        source_code="def solve(a, b): return a",
        explanation="Wrong parameters",
    )
    assert validator.validate_reference(reference, make_spec())


def test_valid_property():
    prop = OracleProperty(
        property_id="P001",
        description="Identity property",
        requirement="Return input unchanged",
        category="functional",
        assertion_code=(
            "def check(candidate, inputs):\n"
            "    return candidate(**inputs) == inputs['x']"
        ),
    )
    assert validator.validate_property(prop) == []


def test_empty_properties():
    assert validator.validate_properties([])


def test_invalid_property_interface():
    prop = OracleProperty(
        property_id="P002",
        description="Invalid interface",
        requirement="Return input unchanged",
        category="functional",
        assertion_code="def verify(x): return True",
    )
    assert validator.validate_property(prop)


# --- Extended Module 3 validation, generator, reviewer, and builder tests ---


class TestOracleValidatorExtended:
    def test_rejects_unsupported_reference_signature_forms(self):
        ref_vararg = ReferenceImplementation(
            source_code="def solve(x, *args): return x",
            explanation="Uses varargs",
        )
        errors = validator.validate_reference(ref_vararg, make_spec())
        assert "Unsupported function signature" in errors

    def test_rejects_forbidden_operations_in_reference(self):
        ref_unsafe = ReferenceImplementation(
            source_code="import os\ndef solve(x): return eval(str(x))",
            explanation="Unsafe reference",
        )
        errors = validator.validate_reference(ref_unsafe, make_spec())
        assert any("Forbidden module import 'os'" in e for e in errors)
        assert any("Forbidden call 'eval()'" in e for e in errors)

    def test_rejects_duplicate_property_ids_and_unsafe_operations(self):
        props = [
            OracleProperty(
                property_id="P001",
                description="Safe check",
                requirement="Req 1",
                category="functional",
                assertion_code="def check(candidate, inputs): return True",
            ),
            OracleProperty(
                property_id="P001",
                description="Duplicate ID",
                requirement="Req 2",
                category="invariant",
                assertion_code="def check(candidate, inputs): return True",
            ),
            OracleProperty(
                property_id="P003",
                description="Unsafe eval",
                requirement="Req 3",
                category="security",
                assertion_code="import subprocess\ndef check(candidate, inputs): return bool(eval('1'))",
            ),
        ]
        errors = validator.validate_properties(props)
        assert any("Duplicate property: P001" in e for e in errors)
        assert any("Forbidden module import 'subprocess'" in e for e in errors)
        assert any("Forbidden call 'eval()'" in e for e in errors)


class TestOracleGeneratorsAndReviewer:
    def test_reference_generator_strips_fences_and_retries_schema(self):
        spec = _full_spec()
        mock_client = MagicMock(spec=LLMClient)
        mock_client.model = "groq/openai/gpt-oss-120b"
        mock_client.last_model_used = "groq/openai/gpt-oss-120b"
        mock_client.generate_json.side_effect = [
            {"explanation": "Missing source_code"},
            {
                "source_code": (
                    "```python\n"
                    "def calculate_invoice(price, quantity, discount):\n"
                    "    return float(price * quantity * (100 - discount) / 100)\n"
                    "```"
                ),
                "explanation": "Direct arithmetic formula",
                "assumptions": [],
                "limitations": [],
            },
        ]

        gen = ReferenceGenerator(client=mock_client, max_schema_retries=1)
        ref = gen.generate(spec)

        assert mock_client.generate_json.call_count == 2
        assert ref.source_code.startswith("def calculate_invoice")
        assert "```" not in ref.source_code
        assert gen.last_model_used == "groq/openai/gpt-oss-120b"

    def test_property_generator_extracts_and_cleans_properties(self):
        spec = _full_spec()
        mock_client = MagicMock(spec=LLMClient)
        mock_client.model = "groq/openai/gpt-oss-120b"
        mock_client.last_model_used = "groq/openai/gpt-oss-120b"
        mock_client.generate_json.return_value = {
            "properties": [
                {
                    "property_id": "P001",
                    "description": "Zero discount preserves subtotal",
                    "requirement": "0% discount yields price * quantity",
                    "category": "boundary",
                    "assertion_code": (
                        "```python\n"
                        "def check(candidate, inputs):\n"
                        "    res = candidate(price=inputs['price'], quantity=inputs['quantity'], discount=0)\n"
                        "    return res == float(inputs['price'] * inputs['quantity'])\n"
                        "```"
                    ),
                }
            ]
        }

        gen = PropertyGenerator(client=mock_client)
        props = gen.generate(spec)

        assert len(props) == 1
        assert props[0].property_id == "P001"
        assert props[0].assertion_code.startswith("def check(candidate, inputs):")

    def test_oracle_reviewer_parses_review_verdict(self):
        spec = _full_spec()
        ref = ReferenceImplementation(
            source_code="def calculate_invoice(price, quantity, discount): return 0.0",
            explanation="Broken",
        )
        prop = OracleProperty(
            property_id="P001",
            description="Returns float",
            requirement="Return float",
            category="functional",
            assertion_code="def check(candidate, inputs): return isinstance(candidate(**inputs), float)",
        )
        mock_client = MagicMock(spec=LLMClient)
        mock_client.model = "gemini/gemini-3.5-flash-lite"
        mock_client.last_model_used = "gemini/gemini-3.5-flash-lite"
        mock_client.generate_json.return_value = {
            "verdict": "needs_revision",
            "issues": ["Reference always returns 0.0"],
            "missing_requirements": ["Compute price * quantity * (1 - discount/100)"],
            "unsupported_assumptions": [],
        }

        reviewer = OracleReviewer(client=mock_client)
        review = reviewer.review(spec, ref, [prop])
        assert review.verdict == "needs_revision"
        assert "Reference always returns 0.0" in review.issues


class TestOracleBuilder:
    def _mock_components(self, ref_code: str, prop_code: str, verdict: str = "acceptable"):
        ref_gen = MagicMock(spec=ReferenceGenerator)
        ref_gen.model = "groq/openai/gpt-oss-120b"
        ref_gen.last_model_used = "groq/openai/gpt-oss-120b"
        ref_gen.generate.return_value = ReferenceImplementation(
            source_code=ref_code,
            explanation="Reference",
        )

        prop_gen = MagicMock(spec=PropertyGenerator)
        prop_gen.model = "groq/openai/gpt-oss-120b"
        prop_gen.last_model_used = "groq/openai/gpt-oss-120b"
        prop_gen.generate.return_value = [
            OracleProperty(
                property_id="P001",
                description="Returns float",
                requirement="Return float",
                category="functional",
                assertion_code=prop_code,
            )
        ]

        reviewer = MagicMock(spec=OracleReviewer)
        reviewer.model = "gemini/gemini-3.5-flash-lite"
        reviewer.last_model_used = "gemini/gemini-3.5-flash-lite"
        reviewer.review.return_value = OracleReview(
            verdict=verdict,
            issues=[] if verdict == "acceptable" else ["Ambiguous rounding"],
        )
        return ref_gen, prop_gen, reviewer

    def test_rejects_ambiguous_specification_with_unresolved_requirements(self):
        spec = _full_spec(unresolved_requirements=["How should fractional cents be rounded?"])
        ref_gen, prop_gen, reviewer = self._mock_components(
            "def calculate_invoice(price, quantity, discount): return 0.0",
            "def check(candidate, inputs): return True",
        )
        builder = OracleBuilder(
            reference_generator=ref_gen,
            property_generator=prop_gen,
            reviewer=reviewer,
        )

        with pytest.raises(ValueError, match="Resolve ambiguous requirements"):
            builder.build(spec)
        ref_gen.generate.assert_not_called()

    def test_static_validation_error_marks_rejected_and_skips_reviewer(self):
        spec = _full_spec()
        ref_gen, prop_gen, reviewer = self._mock_components(
            "def wrong_name(price, quantity, discount): return 0.0",
            "def check(candidate, inputs): return True",
        )
        builder = OracleBuilder(
            reference_generator=ref_gen,
            property_generator=prop_gen,
            reviewer=reviewer,
        )
        bundle = builder.build(spec)

        assert bundle.status == "rejected"
        assert bundle.review.verdict == "needs_revision"
        assert any("Missing entry point: calculate_invoice" in e for e in bundle.validation_errors)
        reviewer.review.assert_not_called()

    @pytest.mark.parametrize(
        "verdict,expected_status",
        [
            ("acceptable", "reviewed"),
            ("needs_revision", "rejected"),
            ("uncertain", "uncertain"),
        ],
    )
    def test_maps_reviewer_verdict_to_bundle_status_and_hash(self, verdict, expected_status):
        spec = _full_spec()
        ref_gen, prop_gen, reviewer = self._mock_components(
            "def calculate_invoice(price, quantity, discount):\n    return float(price * quantity * (100 - discount) / 100)",
            "def check(candidate, inputs):\n    return isinstance(candidate(**inputs), float)",
            verdict=verdict,
        )
        builder = OracleBuilder(
            reference_generator=ref_gen,
            property_generator=prop_gen,
            reviewer=reviewer,
        )
        bundle = builder.build(spec)

        expected_hash = hashlib.sha256(
            spec.model_dump_json().encode("utf-8")
        ).hexdigest()
        assert bundle.status == expected_status
        assert bundle.specification_hash == expected_hash
        assert bundle.reference_model == "groq/openai/gpt-oss-120b"
        assert bundle.reviewer_model == "gemini/gemini-3.5-flash-lite"

    def test_saves_oracle_bundle_artifact(self, tmp_path: Path):
        spec = _full_spec()
        ref_gen, prop_gen, reviewer = self._mock_components(
            "def calculate_invoice(price, quantity, discount):\n    return float(price * quantity * (100 - discount) / 100)",
            "def check(candidate, inputs):\n    return isinstance(candidate(**inputs), float)",
            verdict="acceptable",
        )
        builder = OracleBuilder(
            reference_generator=ref_gen,
            property_generator=prop_gen,
            reviewer=reviewer,
        )
        oracle, out_path = build_oracle_from_spec(
            spec,
            output_dir=tmp_path,
            builder=builder,
        )

        assert out_path.exists()
        reloaded = OracleBundle.model_validate_json(out_path.read_text(encoding="utf-8"))
        assert reloaded == oracle
        assert reloaded.status == "reviewed"


class TestOracleModelConfig:
    def test_oracle_models_prefer_independent_reviewer(self, monkeypatch):
        for var in (
            "REFERENCE_MODEL",
            "PROPERTY_MODEL",
            "REVIEWER_MODEL",
            "GEMINI_MODEL",
        ):
            monkeypatch.delenv(var, raising=False)

        monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
        monkeypatch.setenv("GEMINI_API_KEY", "AQ.test")
        monkeypatch.setenv("SPEC_MODEL", "groq/openai/gpt-oss-120b")
        monkeypatch.setenv("GROQ_MODEL", "groq/openai/gpt-oss-120b")

        assert get_reference_model() == "groq/openai/gpt-oss-120b"
        assert get_property_model() == "groq/openai/gpt-oss-120b"
        assert get_reviewer_model() == DEFAULT_GEMINI_MODEL

        monkeypatch.setenv("REVIEWER_MODEL", "groq/openai/gpt-oss-120b")
        assert get_reviewer_model() == "groq/openai/gpt-oss-120b"
