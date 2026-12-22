"""Requirement-aware threat modelling, generated once per specification."""

import hashlib
import re

from pydantic import ValidationError

from backend.config import get_fallback_models, get_test_model, normalize_model_name
from backend.llm.client import LLMClient
from backend.schemas.oracle import OracleBundle
from backend.schemas.security import SecurityProperty, ThreatModel, ThreatModelDraft
from backend.schemas.specification import SoftwareSpecification
from backend.security.prompts import THREAT_MODEL_PROMPT, build_threat_model_prompt


def spec_hash(specification: SoftwareSpecification) -> str:
    return hashlib.sha256(specification.model_dump_json().encode("utf-8")).hexdigest()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def requirement_texts(specification: SoftwareSpecification) -> list[str]:
    return [
        *specification.security_requirements,
        *specification.functional_requirements,
        *specification.constraints,
    ]


def is_explicit(requirement: str, specification: SoftwareSpecification) -> bool:
    """A property is explicit only if its cited text really is in the specification."""
    cited = _norm(requirement)
    if len(cited) < 8:
        return False
    return any(cited in _norm(text) or _norm(text) in cited for text in requirement_texts(specification) if text)


def oracle_security_properties(oracle: OracleBundle | None, specification: SoftwareSpecification) -> list[SecurityProperty]:
    """Module 3 security properties are executable checks: reuse them."""
    if oracle is None:
        return []
    result = []
    for prop in oracle.properties:
        if prop.category != "security":
            continue
        result.append(
            SecurityProperty(
                property_id=f"ORC-{prop.property_id}",
                description=prop.description,
                category="oracle_security_property",
                severity="high",
                verification_method="dynamic_test",
                origin="explicit_requirement" if is_explicit(prop.requirement, specification) else "inferred_requirement",
                rationale="Executable Module 3 property",
                requirement=prop.requirement,
            )
        )
    return result


class ThreatModelGenerator:
    """The LLM proposes security properties; it is never the authority on whether code is secure."""

    def __init__(
        self,
        model: str | None = None,
        client: LLMClient | None = None,
        fallback_models: list[str] | None = None,
        max_schema_retries: int = 1,
    ):
        self.max_schema_retries = max_schema_retries
        if client is not None:
            self.client = client
            self.model = getattr(client, "model", model or "custom")
        else:
            self.model = normalize_model_name(model) if model is not None else get_test_model()
            self.client = LLMClient(
                model=self.model,
                fallback_models=fallback_models if fallback_models is not None else get_fallback_models(self.model),
                max_tokens=4096,
            )

    def generate(self, specification: SoftwareSpecification, oracle: OracleBundle | None = None) -> ThreatModel:
        base = build_threat_model_prompt(specification)
        prompt = base
        last_error: Exception | None = None
        draft: ThreatModelDraft | None = None
        for _ in range(self.max_schema_retries + 1):
            response = self.client.generate_json(THREAT_MODEL_PROMPT, prompt)
            try:
                draft = ThreatModelDraft.model_validate(response)
                break
            except ValidationError as error:
                last_error = error
                prompt = f"{base}\n\nYour previous JSON failed validation:\n{error}\nReturn corrected JSON."
        if draft is None:
            raise ValueError(f"Threat model response failed validation: {last_error}")

        model = ThreatModel(**draft.model_dump(), specification_hash=spec_hash(specification),
                            generation_model=getattr(self.client, "last_model_used", None) or self.model)
        return finalize_threat_model(model, specification, oracle)


def finalize_threat_model(model: ThreatModel, specification: SoftwareSpecification,
                          oracle: OracleBundle | None) -> ThreatModel:
    """Downgrade unsupported 'explicit' claims, de-duplicate ids, add oracle properties."""
    seen: set[str] = set()
    properties: list[SecurityProperty] = []
    for index, prop in enumerate(model.security_properties, start=1):
        if prop.origin == "explicit_requirement" and not is_explicit(prop.requirement or prop.description, specification):
            model.warnings.append(f"{prop.property_id}: claimed explicit but cites no specification text; treated as inferred")
            prop = prop.model_copy(update={"origin": "inferred_requirement"})
        if prop.property_id in seen:
            prop = prop.model_copy(update={"property_id": f"SEC{index:03d}x"})
        seen.add(prop.property_id)
        properties.append(prop)
    for prop in oracle_security_properties(oracle, specification):
        if prop.property_id not in seen:
            properties.append(prop)
            seen.add(prop.property_id)
    model.security_properties = properties
    return model


def deterministic_threat_model(specification: SoftwareSpecification, oracle: OracleBundle | None) -> ThreatModel:
    """No-LLM fallback: static analysis always applies; explicit security requirements
    are listed for manual review unless an oracle property can check them."""
    properties = [
        SecurityProperty(
            property_id="SEC-STATIC",
            description="No dangerous operations or weak primitives flagged by static analysis",
            category="static_analysis",
            severity="medium",
            verification_method="static_analysis",
            origin="inferred_requirement",
            rationale="Applies to all generated Python code",
        )
    ]
    for index, text in enumerate(specification.security_requirements, start=1):
        properties.append(
            SecurityProperty(
                property_id=f"SEC{index:03d}",
                description=text,
                category="explicit_security_requirement",
                severity="high",
                verification_method="manual_review",
                origin="explicit_requirement",
                rationale="Stated in the specification; no generated test available without an LLM",
                requirement=text,
            )
        )
    model = ThreatModel(
        task_type=specification.task_type,
        trust_boundaries=["Caller-supplied function arguments"],
        security_properties=properties,
        unsupported_checks=["Side effects, logging and state are not observable in the sandbox"],
        specification_hash=spec_hash(specification),
        source="deterministic",
    )
    return finalize_threat_model(model, specification, oracle)
