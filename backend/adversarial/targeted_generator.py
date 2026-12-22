"""Candidate-aware adversarial input generation (one LLM call per round)."""

from typing import Any

from pydantic import ValidationError

from backend.adversarial.prompts import ADVERSARIAL_PROMPT, build_adversarial_prompt
from backend.config import get_fallback_models, get_test_model, normalize_model_name
from backend.llm.client import LLMClient
from backend.schemas.adversarial import AdversarialBatch, AdversarialInput, FailureEvidence
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


class TargetedGenerator:
    """Asks an LLM for inputs likely to distinguish the given implementations."""

    def __init__(
        self,
        model: str | None = None,
        client: LLMClient | None = None,
        fallback_models: list[str] | None = None,
        max_schema_retries: int = 1,
    ):
        self.max_schema_retries = max_schema_retries
        self.last_model_used: str | None = None
        self.last_rejected = 0
        if client is not None:
            self.client = client
            self.model = getattr(client, "model", model or "custom")
        else:
            self.model = (
                normalize_model_name(model) if model is not None else get_test_model()
            )
            self.client = LLMClient(
                model=self.model,
                fallback_models=(
                    fallback_models
                    if fallback_models is not None
                    else get_fallback_models(self.model)
                ),
                max_tokens=4096,
            )

    def generate(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        test_suite: TestSuite,
        failures: list[FailureEvidence],
        tested_inputs: list[dict[str, Any]] | None = None,
        reference_code: str | None = None,
        count: int = 5,
    ) -> list[AdversarialInput]:
        """Return at most ``count`` inputs whose parameter names match the spec exactly."""
        base_prompt = build_adversarial_prompt(
            specification,
            candidates,
            reference_code,
            test_suite.input_domains,
            failures,
            tested_inputs or [],
            count,
        )
        prompt = base_prompt
        expected = {parameter.name for parameter in specification.parameters}
        last_error: ValidationError | None = None

        for _ in range(self.max_schema_retries + 1):
            response = self.client.generate_json(ADVERSARIAL_PROMPT, prompt)
            try:
                batch = AdversarialBatch.model_validate(response)
            except ValidationError as error:
                last_error = error
                prompt = (
                    f"{base_prompt}\n\nIMPORTANT: Your previous JSON failed schema "
                    f"validation:\n{error}\nReturn a corrected JSON object."
                )
                continue

            self.last_model_used = (
                getattr(self.client, "last_model_used", None) or self.model
            )
            valid = [test for test in batch.tests if set(test.inputs) == expected]
            self.last_rejected = len(batch.tests) - len(valid)
            return valid[:count]

        assert last_error is not None
        raise last_error
