"""Dynamic specification extractor powered by an LLM client."""

from pydantic import ValidationError

from backend.config import (
    get_fallback_models,
    get_spec_model,
    normalize_model_name,
)
from backend.llm.client import LLMClient
from backend.requirements.prompts import SYSTEM_PROMPT, build_extraction_prompt
from backend.schemas.specification import SoftwareSpecification


class RequirementExtractor:
    """Extracts a validated SoftwareSpecification from natural-language requirements."""

    def __init__(
        self,
        model: str | None = None,
        client: LLMClient | None = None,
        fallback_models: list[str] | None = None,
        use_fallbacks: bool = True,
        max_schema_retries: int = 1,
    ):
        self.max_schema_retries = max_schema_retries
        self.last_model_used: str | None = None

        if client is not None:
            self.client = client
        else:
            resolved_model = (
                normalize_model_name(model) if model is not None else get_spec_model()
            )
            if fallback_models is not None:
                resolved_fallbacks = fallback_models
            elif use_fallbacks:
                resolved_fallbacks = get_fallback_models(resolved_model)
            else:
                resolved_fallbacks = []
            self.client = LLMClient(
                model=resolved_model,
                fallback_models=resolved_fallbacks,
            )

    def extract(self, requirement: str) -> SoftwareSpecification:
        """Parse an arbitrary software requirement into a SoftwareSpecification."""
        if not requirement or not requirement.strip():
            raise ValueError("Requirement cannot be empty")

        cleaned_requirement = requirement.strip()
        base_prompt = build_extraction_prompt(cleaned_requirement)
        prompt = base_prompt

        last_error: ValidationError | None = None
        for _ in range(self.max_schema_retries + 1):
            raw_spec = self.client.generate_json(SYSTEM_PROMPT, prompt)
            if not raw_spec.get("original_requirement"):
                raw_spec["original_requirement"] = cleaned_requirement

            try:
                spec = SoftwareSpecification.model_validate(raw_spec)
                self.last_model_used = getattr(
                    self.client,
                    "last_model_used",
                    getattr(self.client, "model", None),
                )
                return spec
            except ValidationError as exc:
                last_error = exc
                prompt = (
                    f"{base_prompt}\n\n"
                    "IMPORTANT: Your previous JSON object failed schema validation with these errors:\n"
                    f"{exc}\n"
                    "Return a corrected JSON object matching the exact schema."
                )

        assert last_error is not None
        raise last_error
