"""Dynamic executable behavioural property generator (Module 3)."""

from pydantic import ValidationError

from backend.config import (
    get_fallback_models,
    get_property_model,
    normalize_model_name,
)
from backend.generation.code_utils import extract_python_code
from backend.llm.client import LLMClient
from backend.oracle.prompts import PROPERTY_SYSTEM_PROMPT, build_property_prompt
from backend.schemas.oracle import OracleProperty, PropertyCollection
from backend.schemas.specification import SoftwareSpecification


class PropertyGenerator:
    """Derives independent check(candidate, inputs) behavioural properties from a specification."""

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
                normalize_model_name(model) if model is not None else get_property_model()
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

    def generate(self, specification: SoftwareSpecification) -> list[OracleProperty]:
        """Generate independent executable properties from the specification alone."""
        base_prompt = build_property_prompt(specification)
        prompt = base_prompt
        last_error: ValidationError | None = None

        for _ in range(self.max_schema_retries + 1):
            raw_response = self.client.generate_json(PROPERTY_SYSTEM_PROMPT, prompt)
            try:
                collection = PropertyCollection.model_validate(raw_response)
                for prop in collection.properties:
                    cleaned_code = extract_python_code(
                        prop.assertion_code,
                        entry_point="check",
                    )
                    if cleaned_code:
                        prop.assertion_code = cleaned_code
                self.last_model_used = (
                    getattr(self.client, "last_model_used", None) or self.model
                )
                return collection.properties
            except ValidationError as exc:
                last_error = exc
                prompt = (
                    f"{base_prompt}\n\n"
                    "IMPORTANT: Your previous JSON response failed schema validation:\n"
                    f"{exc}\nReturn a corrected JSON object matching PropertyCollection."
                )

        assert last_error is not None
        raise last_error
