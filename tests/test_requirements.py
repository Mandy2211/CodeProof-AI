"""Automated tests for Module 1: Dynamic Requirement Intelligence Engine."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError

from backend.llm.client import LLMClient
from backend.requirements.extractor import RequirementExtractor
from backend.requirements.prompts import SYSTEM_PROMPT, build_extraction_prompt
from backend.requirements.validator import SpecificationValidator
from backend.schemas.specification import (
    BehaviouralProperty,
    ExampleCase,
    ParameterSpec,
    SoftwareSpecification,
)
from demo import process_requirement


def _make_valid_spec_dict(**overrides) -> dict:
    base = {
        "title": "Top Paid Employees",
        "original_requirement": (
            "Write a Python function that accepts a list of employee records and "
            "returns the three highest-paid employees in descending salary order."
        ),
        "description": "Return up to three employee records sorted by descending salary.",
        "task_type": "data_processing",
        "language": "python",
        "entry_point": "top_paid_employees",
        "parameters": [
            {
                "name": "employees",
                "data_type": "list[dict]",
                "description": "List of employee record dictionaries containing salary",
                "required": True,
            }
        ],
        "return_type": "list[dict]",
        "return_description": "Up to three highest-paid employee records in descending order.",
        "functional_requirements": [
            "Sort employee records by salary in descending order",
            "Return at most three employee records",
        ],
        "constraints": ["Handle input lists with fewer than three records"],
        "security_requirements": [],
        "behavioural_properties": [
            {
                "property_id": "P001",
                "description": "Output contains at most three employees",
                "category": "invariant",
                "verification_method": "deterministic",
            },
            {
                "property_id": "P002",
                "description": "Output salaries are sorted in descending order",
                "category": "functional",
                "verification_method": "property_based",
            },
        ],
        "examples": [
            {
                "description": "Four employees returns top three",
                "inputs": {
                    "employees": [
                        {"name": "A", "salary": 50000},
                        {"name": "B", "salary": 90000},
                        {"name": "C", "salary": 70000},
                        {"name": "D", "salary": 80000},
                    ]
                },
                "expected_output": [
                    {"name": "B", "salary": 90000},
                    {"name": "D", "salary": 80000},
                    {"name": "C", "salary": 70000},
                ],
                "source": "llm_inferred",
            }
        ],
        "allowed_dependencies": [],
        "assumptions": ["Each employee dictionary has a numeric 'salary' field"],
        "unresolved_requirements": [
            "How equal salaries should be tie-broken",
            "How missing or non-numeric salary fields should be handled",
        ],
        "execution_type": "pure_function",
    }
    base.update(overrides)
    return base


class TestSpecificationSchema:
    def test_valid_schema_round_trip(self):
        spec = SoftwareSpecification.model_validate(_make_valid_spec_dict())
        assert spec.title == "Top Paid Employees"
        assert spec.language == "python"
        assert spec.examples[0].source == "llm_inferred"
        reloaded = SoftwareSpecification.model_validate_json(spec.model_dump_json())
        assert reloaded == spec

    def test_invalid_task_type_rejected(self):
        with pytest.raises(ValidationError):
            SoftwareSpecification.model_validate(
                _make_valid_spec_dict(task_type="unknown_category")
            )

    def test_invalid_execution_type_rejected(self):
        with pytest.raises(ValidationError):
            SoftwareSpecification.model_validate(
                _make_valid_spec_dict(execution_type="distributed_cluster")
            )

    def test_example_defaults_to_llm_inferred(self):
        example = ExampleCase(
            description="Empty list",
            inputs={"employees": []},
            expected_output=[],
        )
        assert example.source == "llm_inferred"


class TestLLMClient:
    @staticmethod
    def _mock_response(content: str | None):
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
        )

    def test_requires_non_empty_model(self):
        with pytest.raises(ValueError, match="must not be empty"):
            LLMClient(model="   ")

    def test_generate_raises_on_empty_response(self):
        client = LLMClient(model="openai/gpt-4o-mini")
        with patch("backend.llm.client.completion", return_value=self._mock_response("")):
            with pytest.raises(ValueError, match="Empty LLM response"):
                client.generate("sys", "user")

    def test_generate_json_parses_fenced_and_prose_responses(self):
        client = LLMClient(model="openai/gpt-4o-mini")
        fenced = '```json\n{"a": 1, "b": "ok"}\n```'
        with patch("backend.llm.client.completion", return_value=self._mock_response(fenced)):
            assert client.generate_json("sys", "user") == {"a": 1, "b": "ok"}

        prose = 'Here is the extracted JSON:\n{"title": "Test", "count": 2}\nHope this helps.'
        with patch("backend.llm.client.completion", return_value=self._mock_response(prose)):
            assert client.generate_json("sys", "user") == {"title": "Test", "count": 2}

    def test_generate_json_retries_on_malformed_json(self):
        client = LLMClient(model="openai/gpt-4o-mini", max_retries=1)
        responses = [
            self._mock_response("not valid json at all"),
            self._mock_response('{"recovered": true}'),
        ]
        with patch("backend.llm.client.completion", side_effect=responses) as mock_comp:
            result = client.generate_json("sys", "user")
            assert result == {"recovered": True}
            assert mock_comp.call_count == 2

    def test_generate_json_raises_after_exhausting_retries(self):
        client = LLMClient(model="openai/gpt-4o-mini", max_retries=1)
        with patch(
            "backend.llm.client.completion",
            return_value=self._mock_response("still not json"),
        ):
            with pytest.raises(ValueError, match="Failed to obtain valid JSON"):
                client.generate_json("sys", "user")


class TestPromptsAndExtractor:
    def test_build_extraction_prompt_embeds_schema_and_requirement(self):
        prompt = build_extraction_prompt("Validate passwords.")
        assert "SoftwareSpecification" in prompt
        assert "<requirement>\nValidate passwords.\n</requirement>" in prompt
        assert "Do not generate implementation code." in SYSTEM_PROMPT

    def test_extractor_rejects_empty_requirement(self):
        mock_client = MagicMock(spec=LLMClient)
        extractor = RequirementExtractor(client=mock_client)
        with pytest.raises(ValueError, match="Requirement cannot be empty"):
            extractor.extract("   \n  ")
        mock_client.generate_json.assert_not_called()

    @pytest.mark.parametrize(
        "category,entry_point,requirement",
        [
            (
                "data_processing",
                "top_paid_employees",
                "Find the three highest-paid employees from a list of employee records.",
            ),
            (
                "authentication",
                "validate_password",
                "Validate a password with >=8 chars, 1 uppercase, 1 lowercase, and 1 digit.",
            ),
            (
                "algorithm",
                "bfs_shortest_path",
                "Implement breadth-first search to find the shortest path in an unweighted graph.",
            ),
            (
                "business_logic",
                "detect_duplicate_transactions",
                "Detect duplicate financial transactions occurring within a configurable time window.",
            ),
            (
                "utility",
                "remove_duplicates",
                "Simplify duplicate removal from a list while preserving insertion order.",
            ),
        ],
    )
    def test_extractor_handles_diverse_unrelated_categories(
        self, category, entry_point, requirement
    ):
        payload = _make_valid_spec_dict(
            title=f"Spec for {entry_point}",
            task_type=category,
            entry_point=entry_point,
            original_requirement="",
        )
        mock_client = MagicMock(spec=LLMClient)
        mock_client.generate_json.return_value = payload

        extractor = RequirementExtractor(client=mock_client)
        spec = extractor.extract(requirement)

        assert spec.task_type == category
        assert spec.entry_point == entry_point
        assert spec.original_requirement == requirement


class TestSpecificationValidator:
    def setup_method(self):
        self.validator = SpecificationValidator()

    def test_valid_specification_with_unresolved_requirements_flags_clarification(self):
        spec = SoftwareSpecification.model_validate(_make_valid_spec_dict())
        result = self.validator.validate(spec)

        assert result["valid"] is True
        assert result["requires_clarification"] is True
        assert result["errors"] == []
        assert "How equal salaries should be tie-broken" in result["warnings"]

    def test_clear_specification_does_not_require_clarification(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(unresolved_requirements=[])
        )
        result = self.validator.validate(spec)
        assert result["valid"] is True
        assert result["requires_clarification"] is False
        assert result["warnings"] == []

    def test_rejects_unsupported_execution_type(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(execution_type="api_endpoint")
        )
        result = self.validator.validate(spec)
        assert result["valid"] is False
        assert "Execution type not supported by the current MVP" in result["errors"]

    def test_rejects_unsupported_language(self):
        spec = SoftwareSpecification.model_validate(_make_valid_spec_dict(language="rust"))
        result = self.validator.validate(spec)
        assert result["valid"] is False
        assert any("Language 'rust'" in err for err in result["errors"])

    def test_rejects_invalid_and_duplicate_identifiers(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(
                entry_point="class",
                parameters=[
                    ParameterSpec(
                        name="def", data_type="int", description="bad", required=True
                    ).model_dump(),
                    ParameterSpec(
                        name="x", data_type="int", description="ok", required=True
                    ).model_dump(),
                    ParameterSpec(
                        name="x", data_type="int", description="dup", required=True
                    ).model_dump(),
                ],
            )
        )
        result = self.validator.validate(spec)
        assert result["valid"] is False
        assert "Invalid entry_point: class" in result["errors"]
        assert "Duplicate parameter names" in result["errors"]
        assert "Invalid parameter: def" in result["errors"]

    def test_rejects_empty_functional_requirements_and_duplicate_property_ids(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(
                functional_requirements=[],
                behavioural_properties=[
                    BehaviouralProperty(
                        property_id="P001",
                        description="Prop A",
                        category="functional",
                        verification_method="deterministic",
                    ).model_dump(),
                    BehaviouralProperty(
                        property_id="P001",
                        description="Prop B",
                        category="invariant",
                        verification_method="property_based",
                    ).model_dump(),
                ],
            )
        )
        result = self.validator.validate(spec)
        assert result["valid"] is False
        assert "At least one functional requirement is required" in result["errors"]
        assert "Duplicate behavioural property IDs" in result["errors"]

    def test_warns_on_missing_properties_and_auth_without_security_reqs(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(
                task_type="authentication",
                security_requirements=[],
                behavioural_properties=[],
                unresolved_requirements=[],
            )
        )
        result = self.validator.validate(spec)
        assert result["valid"] is True
        assert "No behavioural properties defined" in result["warnings"]
        assert (
            "Authentication task has no explicit security requirements defined"
            in result["warnings"]
        )

    def test_warns_on_unknown_example_parameter_and_parameter_ordering(self):
        spec = SoftwareSpecification.model_validate(
            _make_valid_spec_dict(
                parameters=[
                    ParameterSpec(
                        name="limit",
                        data_type="int",
                        description="Max results",
                        required=False,
                        default_value=3,
                    ).model_dump(),
                    ParameterSpec(
                        name="employees",
                        data_type="list[dict]",
                        description="Records",
                        required=True,
                    ).model_dump(),
                ],
                examples=[
                    ExampleCase(
                        description="Bad input key",
                        inputs={"unknown_arg": []},
                        expected_output=[],
                    ).model_dump()
                ],
                unresolved_requirements=[],
            )
        )
        result = self.validator.validate(spec)
        assert result["valid"] is True
        assert any("appears after an optional parameter" in w for w in result["warnings"])
        assert any("unknown parameter(s)" in w for w in result["warnings"])


class TestArtifactPersistence:
    def test_process_requirement_saves_json_artifact(self, tmp_path: Path):
        mock_client = MagicMock(spec=LLMClient)
        mock_client.generate_json.return_value = _make_valid_spec_dict()
        extractor = RequirementExtractor(client=mock_client)

        result, artifact_path = process_requirement(
            "Find top 3 paid employees.",
            output_dir=tmp_path,
            extractor=extractor,
            validator=SpecificationValidator(),
        )

        assert artifact_path.exists()
        saved = json.loads(artifact_path.read_text(encoding="utf-8"))
        assert saved == result
        assert saved["specification"]["entry_point"] == "top_paid_employees"
        assert saved["validation"]["valid"] is True
        assert saved["validation"]["requires_clarification"] is True
