"""Prompts for Module 2: independent candidate implementation generation."""

import json
from backend.schemas.specification import SoftwareSpecification


GENERATION_SYSTEM_PROMPT = """You are a senior Python software engineer.
Implement the given SoftwareSpecification in clean, reliable, production-quality Python 3.

Rules:
1. Return ONLY valid Python source code. Do not include markdown prose, explanations, or unit tests.
2. Define the exact top-level function name given by entry_point with the specified parameters.
3. Satisfy all functional requirements, constraints, security requirements, and behavioural properties.
4. Prefer clear, idiomatic standard-library Python without unnecessary complexity or dead code.
5. Do not include if __name__ == "__main__": blocks, demo calls, or print statements.
6. Respect allowed_dependencies when specified; avoid unnecessary third-party libraries."""


def build_generation_prompt(spec: SoftwareSpecification) -> str:
    """Build an implementation prompt from a validated SoftwareSpecification."""
    params_signature = ", ".join(
        f"{p.name}: {p.data_type}"
        + ("" if p.required else f" = {p.default_value!r}")
        for p in spec.parameters
    )
    contract = {
        "title": spec.title,
        "description": spec.description,
        "task_type": spec.task_type,
        "execution_type": spec.execution_type,
        "signature": f"def {spec.entry_point}({params_signature}) -> {spec.return_type}:",
        "parameters": [p.model_dump() for p in spec.parameters],
        "return_type": spec.return_type,
        "return_description": spec.return_description,
        "functional_requirements": spec.functional_requirements,
        "constraints": spec.constraints,
        "security_requirements": spec.security_requirements,
        "behavioural_properties": [
            {
                "id": prop.property_id,
                "category": prop.category,
                "description": prop.description,
            }
            for prop in spec.behavioural_properties
        ],
        "allowed_dependencies": spec.allowed_dependencies,
        "assumptions": spec.assumptions,
        "unresolved_requirements": spec.unresolved_requirements,
    }
    return (
        "Implement the following Python specification.\n"
        "Return ONLY Python source code implementing the contract below:\n\n"
        f"{json.dumps(contract, indent=2)}"
    )
