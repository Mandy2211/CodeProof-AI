"""Independent oracle reviewer for preliminary quality control (Module 3)."""

from pydantic import ValidationError

from backend.config import (
    get_fallback_models,
    get_reviewer_model,
    normalize_model_name,
)
from backend.llm.client import LLMClient
from backend.oracle.prompts import REVIEW_SYSTEM_PROMPT, build_review_prompt
from backend.schemas.oracle import (
    OracleProperty,
    OracleReview,
    ReferenceImplementation,
)
from backend.schemas.specification import SoftwareSpecification


class OracleReviewer:
    """Critically evaluates a generated reference and property set against the specification."""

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
                normalize_model_name(model) if model is not None else get_reviewer_model()
            )
            resolved_fallbacks = (
                fallback_models
                if fallback_models is not None
                else get_fallback_models(self.model)
            )
            self.client = LLMClient(
                model=self.model,
                fallback_models=resolved_fallbacks,
            )

    def review(
        self,
        specification: SoftwareSpecification,
        reference: ReferenceImplementation,
        properties: list[OracleProperty],
    ) -> OracleReview:
        """Review the provisional reference and properties without assuming correctness."""
        base_prompt = build_review_prompt(specification, reference, properties)
        prompt = base_prompt
        last_error: ValidationError | None = None

        for _ in range(self.max_schema_retries + 1):
            response = self.client.generate_json(REVIEW_SYSTEM_PROMPT, prompt)
            try:
                review = OracleReview.model_validate(response)
                self.last_model_used = (
                    getattr(self.client, "last_model_used", None) or self.model
                )
                return review
            except ValidationError as exc:
                last_error = exc
                prompt = (
                    f"{base_prompt}\n\n"
                    "IMPORTANT: Your previous JSON response failed schema validation:\n"
                    f"{exc}\nReturn a corrected JSON object matching OracleReview."
                )

        assert last_error is not None
        raise last_error
