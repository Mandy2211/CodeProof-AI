"""LLM-powered dynamic test planning engine (Module 4)."""

from pydantic import ValidationError

from backend.config import (
    get_fallback_models,
    get_test_model,
    normalize_model_name,
)
from backend.llm.client import LLMClient
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestPlan
from backend.testing.prompts import TEST_PLANNING_PROMPT, build_test_planning_prompt


class TestPlanner:
    """Generates a structured TestPlan from a specification and oracle property metadata."""

    def __init__(
        self,
        model: str | None = None,
        client: LLMClient | None = None,
        fallback_models: list[str] | None = None,
        max_schema_retries: int = 1,
    ):
        self.max_schema_retries = max_schema_retries
        self.last_model_used: str | None = None

        if client is not None:
            self.client = client
            self.model = getattr(client, "model", model or "custom")
        else:
            self.model = (
                normalize_model_name(model) if model is not None else get_test_model()
            )
            resolved_fallbacks = (
                fallback_models
                if fallback_models is not None
                else get_fallback_models(self.model)
            )
            self.client = LLMClient(
                model=self.model,
                fallback_models=resolved_fallbacks,
                max_tokens=8192,
            )

    def generate(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
    ) -> TestPlan:
        """Produce a validated TestPlan without inspecting reference or candidate source code."""
        base_prompt = build_test_planning_prompt(specification, oracle)
        prompt = base_prompt
        last_error: ValidationError | None = None

        for _ in range(self.max_schema_retries + 1):
            response = self.client.generate_json(TEST_PLANNING_PROMPT, prompt)
            try:
                plan = TestPlan.model_validate(response)
                # Enforce provenance: the LLM cannot claim ground-truth expectations.
                for case in plan.targeted_tests:
                    case.generation_source = "llm"
                    if case.expected_output_known:
                        case.expectation_source = "llm_inferred"
                    else:
                        case.expectation_source = "oracle_pending"

                self.last_model_used = (
                    getattr(self.client, "last_model_used", None) or self.model
                )
                return plan
            except ValidationError as exc:
                last_error = exc
                prompt = (
                    f"{base_prompt}\n\n"
                    "IMPORTANT: Your previous JSON response failed schema validation:\n"
                    f"{exc}\nReturn a corrected JSON object matching TestPlan."
                )

        assert last_error is not None
        raise last_error
