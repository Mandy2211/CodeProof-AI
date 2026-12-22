"""Pydantic schemas for Module 11: eligibility gates, Pareto ranking, recommendation."""

from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_WEIGHTS = {
    "median_runtime_ms": 0.35,
    "peak_memory_kb": 0.20,
    "sloc": 0.25,
    "cyclomatic_complexity": 0.20,
}


class CandidateMetrics(BaseModel):
    """Aggregated evidence for one original or rewritten implementation."""

    candidate_id: str
    model_name: str = "unknown"
    parent_candidate_id: str | None = None
    candidate_type: Literal["original", "rewrite"] = "original"

    # Correctness (Module 6; rewrites inherit their parent's evidence through Module 8 equivalence)
    verified_tests: int = 0
    passed_verified_tests: int = 0
    confirmed_functional_failures: int = 0
    suspected_functional_failures: int = 0
    unresolved_correctness_checks: int = 0
    correctness_source: str = "missing"
    rewrite_status: str | None = None
    rewrite_reasons: list[str] = Field(default_factory=list)

    # Security (Module 10)
    security_status: str = "missing"
    security_reasons: list[str] = Field(default_factory=list)

    # Structure (Module 7)
    sloc: int | None = None
    ast_nodes: int | None = None
    cyclomatic_complexity: int | None = None
    maintainability_index: float | None = None

    # Performance (Module 9), on one shared representative workload
    median_runtime_ms: float | None = None
    peak_memory_kb: float | None = None
    representative_workload: str | None = None
    performance_complete: bool = False
    performance_output_mismatches: int = 0
    performance_note: str = ""

    notes: list[str] = Field(default_factory=list)


class RankingConfig(BaseModel):
    weights: dict[str, float] = Field(default_factory=lambda: dict(DEFAULT_WEIGHTS))
    minimum_verified_tests: int = Field(default=10, ge=0)
    require_performance: bool = True
    require_security: bool = True
    hold_suspected_failures: bool = True
    # Noise-aware comparison: differences within tolerance are ties.
    runtime_relative_tolerance: float = Field(default=0.05, ge=0)
    runtime_noise_floor_ms: float = Field(default=0.01, ge=0)
    memory_relative_tolerance: float = Field(default=0.05, ge=0)
    memory_absolute_tolerance_kb: float = Field(default=1.0, ge=0)


class EligibilityDecision(BaseModel):
    candidate_id: str
    status: Literal["eligible", "rejected", "review_required", "insufficient_evidence"]
    rejected: list[str] = Field(default_factory=list)
    review: list[str] = Field(default_factory=list)
    insufficient: list[str] = Field(default_factory=list)

    @property
    def reasons(self) -> list[str]:
        return [*self.rejected, *self.review, *self.insufficient]


class RankedCandidate(BaseModel):
    candidate_id: str
    rank: int
    score: float
    pareto_optimal: bool
    dominated_by: list[str] = Field(default_factory=list)
    normalized: dict[str, float] = Field(default_factory=dict)


class Recommendation(BaseModel):
    candidate_id: str | None = None
    model_name: str | None = None
    candidate_type: str | None = None
    parent_candidate_id: str | None = None
    headline: str
    reasons: list[str] = Field(default_factory=list)
    trade_offs: list[str] = Field(default_factory=list)
    improvements: dict[str, float | None] = Field(default_factory=dict)
    excluded: dict[str, list[str]] = Field(default_factory=dict)
    caveats: list[str] = Field(default_factory=list)


class RankingReport(BaseModel):
    config: RankingConfig
    objectives: list[str]
    effective_weights: dict[str, float]
    candidates: dict[str, CandidateMetrics]
    decisions: dict[str, EligibilityDecision]
    eligible: list[str] = Field(default_factory=list)
    frontier: list[str] = Field(default_factory=list)
    ranked: list[RankedCandidate] = Field(default_factory=list)
    recommended_candidate_id: str | None = None
    recommendation: Recommendation | None = None
    notes: list[str] = Field(default_factory=list)
