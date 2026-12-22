"""Pydantic schemas for reproducible evaluation evidence and the final report."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.schemas.ranking import RankingReport


class EvidenceRecord(BaseModel):
    """One concrete, reproducible failure with its provenance."""

    evidence_id: str
    evaluation_id: str
    candidate_id: str
    source_code_hash: str
    failure_type: Literal["functional", "security", "regression", "performance"]
    confidence: Literal["confirmed", "suspected", "inconclusive"]
    severity: str | None = None
    requirement_id: str | None = None
    requirement: str | None = None
    discovery_method: str
    original_input: dict[str, Any] = Field(default_factory=dict)
    minimized_input: dict[str, Any] | None = None
    expected_output: Any = None
    actual_output: Any = None
    oracle_origin: str
    reproduced: bool | None = None
    description: str = ""


class EnvironmentInfo(BaseModel):
    python_version: str
    platform: str
    sandbox_image: str | None = None
    sandbox_image_id: str | None = None
    sandbox_python: str | None = None
    execution_limits: dict[str, Any] = Field(default_factory=dict)
    tool_versions: dict[str, str | None] = Field(default_factory=dict)
    models: dict[str, str | None] = Field(default_factory=dict)
    seeds: dict[str, int | None] = Field(default_factory=dict)


class ResearchMetrics(BaseModel):
    """Module 14 experiment metrics; None where the evaluation produced no data."""

    implementations_evaluated: int = 0
    verified_failure_discovery_rate: float | None = None
    adversarial_testing_yield: float | None = None
    security_violation_discovery_rate: float | None = None
    simplification_acceptance_rate: float | None = None
    median_sloc_reduction_pct: float | None = None
    median_runtime_speedup: float | None = None
    median_memory_reduction_pct: float | None = None
    counterexample_reduction: float | None = None
    reproduction_rate: float | None = None
    security_regression_rate: float | None = None


class FinalReport(BaseModel):
    evaluation_id: str
    created_at: str
    specification_hash: str
    specification: dict[str, Any]
    candidates: dict[str, dict[str, Any]] = Field(default_factory=dict)  # id -> {source_hash, model, type, parent}
    summary: dict[str, Any] = Field(default_factory=dict)
    ranking: RankingReport
    evidence: list[EvidenceRecord] = Field(default_factory=list)
    research_metrics: ResearchMetrics = Field(default_factory=ResearchMetrics)
    environment: EnvironmentInfo | None = None
    artifact_hashes: dict[str, str] = Field(default_factory=dict)
    limitations: list[str] = Field(default_factory=list)
