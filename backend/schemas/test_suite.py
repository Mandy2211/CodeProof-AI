"""Pydantic schemas for Module 4: Dynamic Test Case & Adversarial Input Generation."""

import math
from typing import Any, Literal
from pydantic import BaseModel, Field, model_validator


class InputDomain(BaseModel):
    """Recursive machine-readable input domain description for Hypothesis strategies."""

    data_type: Literal[
        "integer",
        "float",
        "string",
        "boolean",
        "list",
        "object",
        "enum",
    ]
    min_value: float | None = None
    max_value: float | None = None
    min_size: int = Field(default=0, ge=0)
    max_size: int = Field(default=20, ge=0, le=1000)
    alphabet: str | None = None
    choices: list[Any] = Field(default_factory=list)
    items: "InputDomain | None" = None
    fields: dict[str, "InputDomain"] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_domain(self) -> "InputDomain":
        if self.min_size > self.max_size:
            raise ValueError("Invalid size range")

        for bound in (self.min_value, self.max_value):
            if bound is not None and not math.isfinite(bound):
                raise ValueError("Numeric bounds must be finite")

        if (
            self.min_value is not None
            and self.max_value is not None
            and self.min_value > self.max_value
        ):
            raise ValueError("Invalid numeric range")

        if self.data_type == "list" and self.items is None:
            raise ValueError("List requires item domain")

        if self.data_type == "enum" and not self.choices:
            raise ValueError("Enum requires choices")

        if self.data_type == "integer":
            for value in (self.min_value, self.max_value):
                if value is not None and not float(value).is_integer():
                    raise ValueError("Integer bounds required")

        if self.data_type == "string" and self.alphabet == "":
            raise ValueError("Empty alphabet")

        return self


InputDomain.model_rebuild()


class GeneratedTestCase(BaseModel):
    """A single generated test input with explicit provenance and validity metadata."""

    test_id: str
    inputs: dict[str, Any]
    category: Literal[
        "normal",
        "boundary",
        "invalid",
        "random",
        "adversarial",
        "metamorphic",
        "security",
    ]
    description: str
    target_requirements: list[str] = Field(default_factory=list)
    target_properties: list[str] = Field(default_factory=list)
    expected_behavior: str = ""
    expected_output: Any = None
    expected_output_known: bool = False
    expectation_source: Literal[
        "user_provided",
        "llm_inferred",
        "oracle_pending",
        "property_pending",
    ] = "oracle_pending"
    input_validity: Literal["valid", "invalid", "uncertain"] = "uncertain"
    generation_source: Literal[
        "llm",
        "hypothesis",
        "boundary_engine",
        "user_example",
    ] = "llm"


class TestPlan(BaseModel):
    """LLM-generated test planning blueprint used to synthesize reproducible test suites."""

    input_domains: dict[str, InputDomain]
    targeted_tests: list[GeneratedTestCase]
    cross_parameter_constraints: list[str] = Field(default_factory=list)
    potential_failure_modes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class TestSuite(BaseModel):
    """Concrete, reproducible dynamic test suite artifact ready for Module 5 execution."""

    specification_hash: str
    generation_model: str
    seed: int
    hypothesis_version: str = ""
    input_domains: dict[str, InputDomain]
    test_cases: list[GeneratedTestCase]
    potential_failure_modes: list[str]
    cross_parameter_constraints: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    validation_warnings: list[str] = Field(default_factory=list)
