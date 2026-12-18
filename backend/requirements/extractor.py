"""Dynamic specification extractor powered by an LLM client."""

from backend.config import get_spec_model
from backend.llm.client import LLMClient
from backend.requirements.prompts import SYSTEM_PROMPT, build_extraction_prompt
from backend.schemas.specification import SoftwareSpecification


class RequirementExtractor:
    """Extracts a validated SoftwareSpecification from natural-language requirements."""

    def __init__(self, model: str | None = None, client: LLMClient | None = None):
        if client is not None:
            self.client = client
        else:
            resolved_model = model or get_spec_model()
            self.client = LLMClient(model=resolved_model)

    def extract(self, requirement: str) -> SoftwareSpecification:
        """Parse an arbitrary software requirement into a SoftwareSpecification."""
        if not requirement or not requirement.strip():
            raise ValueError("Requirement cannot be empty")

        cleaned_requirement = requirement.strip()
        prompt = build_extraction_prompt(cleaned_requirement)
        raw_spec = self.client.generate_json(SYSTEM_PROMPT, prompt)

        if not raw_spec.get("original_requirement"):
            raw_spec["original_requirement"] = cleaned_requirement

        return SoftwareSpecification.model_validate(raw_spec)
