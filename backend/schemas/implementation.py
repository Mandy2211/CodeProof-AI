"""Schemas for Module 2: Multi-LLM Implementation Generation."""

from typing import Literal
from pydantic import BaseModel, Field

from backend.schemas.specification import SoftwareSpecification


class CandidateImplementation(BaseModel):
    """A single candidate implementation produced by one LLM provider/model."""

    candidate_id: str
    provider: str
    model: str
    status: Literal["generated", "failed"]
    code: str = ""
    syntax_valid: bool = False
    entry_point_present: bool = False
    sloc: int = 0
    imports: list[str] = Field(default_factory=list)
    defined_functions: list[str] = Field(default_factory=list)
    entry_point_parameters: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    generation_time_ms: int | None = None
    error: str | None = None


class ImplementationBatch(BaseModel):
    """Collection of independent candidate implementations for one specification."""

    spec_title: str
    entry_point: str
    specification: SoftwareSpecification
    candidates: list[CandidateImplementation]
    successful_count: int
    failed_count: int
