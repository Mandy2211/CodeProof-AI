"""Generic, problem-agnostic software specification schema."""

from typing import Any, Literal
from pydantic import BaseModel, Field


class ParameterSpec(BaseModel):
    """Specification for a single input parameter of the target entry point."""

    name: str
    data_type: str
    description: str
    required: bool = True
    default_value: Any = None


class BehaviouralProperty(BaseModel):
    """A testable behavioural property or invariant derived from requirements."""

    property_id: str
    description: str
    category: Literal[
        "functional",
        "invariant",
        "boundary",
        "security",
        "error_handling",
        "performance",
    ]
    verification_method: Literal[
        "deterministic",
        "property_based",
        "differential",
        "metamorphic",
        "static_analysis",
        "llm_oracle",
    ]


class ExampleCase(BaseModel):
    """Example input/output pair; LLM-generated examples are never ground truth."""

    description: str
    inputs: dict[str, Any]
    expected_output: Any
    source: Literal["user_provided", "llm_inferred"] = "llm_inferred"
    notes: str | None = None


class SoftwareSpecification(BaseModel):
    """Machine-readable behavioural contract extracted from arbitrary requirements."""

    title: str
    original_requirement: str
    description: str
    task_type: Literal[
        "algorithm",
        "data_processing",
        "authentication",
        "api",
        "utility",
        "business_logic",
        "other",
    ]
    language: str = "python"
    entry_point: str
    parameters: list[ParameterSpec]
    return_type: str
    return_description: str
    functional_requirements: list[str]
    constraints: list[str] = Field(default_factory=list)
    security_requirements: list[str] = Field(default_factory=list)
    behavioural_properties: list[BehaviouralProperty] = Field(default_factory=list)
    examples: list[ExampleCase] = Field(default_factory=list)
    allowed_dependencies: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    unresolved_requirements: list[str] = Field(default_factory=list)
    execution_type: Literal[
        "pure_function",
        "stateful_function",
        "api_endpoint",
        "multi_file",
    ]
