"""LLM-guided rewrite generation (one rewrite per original candidate)."""

from pydantic import BaseModel, ValidationError

from backend.config import get_fallback_models, get_test_model, normalize_model_name
from backend.generation.code_utils import extract_python_code
from backend.llm.client import LLMClient
from backend.schemas.adversarial import FailureEvidence
from backend.schemas.quality import QualityReport
from backend.schemas.simplification import RewriteCandidate, SimplificationOpportunity
from backend.schemas.specification import SoftwareSpecification
from backend.simplification.prompts import SIMPLIFICATION_PROMPT, build_simplification_prompt


class RewriteResponse(BaseModel):
    source_code: str
    explanation: str = ""


class SimplificationGenerator:
    """Asks an LLM for a simpler, behaviour-preserving implementation."""

    def __init__(
        self,
        model: str | None = None,
        client: LLMClient | None = None,
        fallback_models: list[str] | None = None,
    ):
        self.last_model_used: str | None = None
        if client is not None:
            self.client = client
            self.model = getattr(client, "model", model or "custom")
        else:
            self.model = normalize_model_name(model) if model else get_test_model()
            self.client = LLMClient(
                model=self.model,
                fallback_models=(
                    fallback_models if fallback_models is not None
                    else get_fallback_models(self.model)
                ),
                max_tokens=4096,
            )

    def generate(
        self,
        candidate_id: str,
        source_code: str,
        specification: SoftwareSpecification,
        quality_report: QualityReport | None = None,
        opportunities: list[SimplificationOpportunity] | None = None,
        counterexamples: list[FailureEvidence] | None = None,
    ) -> RewriteCandidate:
        prompt = build_simplification_prompt(
            specification, source_code, quality_report,
            opportunities or [], counterexamples or [],
        )
        response = self.client.generate_json(SIMPLIFICATION_PROMPT, prompt)
        try:
            parsed = RewriteResponse.model_validate(response)
        except ValidationError as error:
            raise ValueError(f"Invalid rewrite response: {error}") from error

        self.last_model_used = getattr(self.client, "last_model_used", None) or self.model
        code = extract_python_code(parsed.source_code, specification.entry_point) or parsed.source_code
        return RewriteCandidate(
            rewrite_id=f"{candidate_id}__llm",
            original_candidate_id=candidate_id,
            source_code=code.strip() + "\n",
            strategy="llm",
            explanation=parsed.explanation[:2000],
        )
