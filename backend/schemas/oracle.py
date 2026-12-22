"""Pydantic schemas for Module 3: Dynamic Reference Oracle Generation."""

from typing import Literal
from pydantic import BaseModel, Field


class ReferenceImplementation(BaseModel):
    """Provisional reference implementation derived purely from the specification."""

    source_code: str
    explanation: str
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class OracleProperty(BaseModel):
    """Executable behavioural property check(candidate, inputs) -> bool."""

    property_id: str
    description: str
    requirement: str
    category: Literal[
        "functional",
        "boundary",
        "invariant",
        "metamorphic",
        "security",
    ]
    assertion_code: str


class PropertyCollection(BaseModel):
    """Container schema used to validate property generator JSON responses."""

    properties: list[OracleProperty]


class OracleReview(BaseModel):
    """Findings produced by the independent oracle reviewer."""

    verdict: Literal["acceptable", "needs_revision", "uncertain"]
    issues: list[str] = Field(default_factory=list)
    missing_requirements: list[str] = Field(default_factory=list)
    unsupported_assumptions: list[str] = Field(default_factory=list)


class OracleBundle(BaseModel):
    """Combined verification oracle artifacts bound to a specific specification hash."""

    specification_hash: str
    reference_model: str
    property_model: str
    reviewer_model: str
    reference: ReferenceImplementation
    properties: list[OracleProperty]
    review: OracleReview
    validation_errors: list[str] = Field(default_factory=list)
    status: Literal["generated", "reviewed", "uncertain", "rejected"] = "generated"
