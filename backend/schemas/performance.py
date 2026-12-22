"""Pydantic schemas for Module 9: Runtime & Memory Performance Analysis."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class WorkloadDimension(BaseModel):
    """One scalable input dimension, derived from Module 4 input domains."""

    parameter_path: list[str | int]
    scaling_type: Literal["list_length", "string_length", "integer_value"]
    size_metric: str
    min_size: int
    max_size: int
    suggested_sizes: list[int] = Field(default_factory=list)


class PerformanceWorkload(BaseModel):
    """A concrete input. Generated once and reused for every implementation."""

    workload_id: str
    family: str
    input_size: int
    inputs: dict[str, Any]


class PerformanceMeasurement(BaseModel):
    workload_id: str
    family: str
    input_size: int
    status: str
    runtime_samples_ms: list[float] = Field(default_factory=list)
    median_runtime_ms: float | None = None
    p95_runtime_ms: float | None = None
    runtime_std_ms: float | None = None
    peak_python_memory_kb: float | None = None
    output_matches_reference: bool | None = None
    error_type: str | None = None
    error_message: str | None = None


class ComplexityEstimate(BaseModel):
    """Empirical growth estimate (curve fitting), not a proof of asymptotic complexity."""

    family: str
    estimated_growth: str | None = None
    runner_up: str | None = None
    ambiguous: bool = False
    empirical_exponent: float | None = None
    model_errors: dict[str, float] = Field(default_factory=dict)
    points_used: int = 0
    reason: str = ""


class PerformanceReport(BaseModel):
    """All measurements for one implementation."""

    implementation_id: str
    kind: Literal["original", "rewrite", "reference"]
    parent_candidate_id: str | None = None
    measurements: list[PerformanceMeasurement] = Field(default_factory=list)
    complexity: dict[str, ComplexityEstimate] = Field(default_factory=dict)
    functional_mismatches: int = 0
    failed_workloads: int = 0
    eligible: bool = True
    ineligibility_reasons: list[str] = Field(default_factory=list)


class WorkloadComparison(BaseModel):
    workload_id: str
    family: str
    input_size: int
    baseline_runtime_ms: float | None = None
    other_runtime_ms: float | None = None
    speedup: float | None = None
    runtime_reduction_pct: float | None = None
    memory_reduction_pct: float | None = None
    note: str = ""


class PerformanceComparison(BaseModel):
    """Other implementation relative to a baseline on identical workloads."""

    baseline_id: str
    other_id: str
    workloads: list[WorkloadComparison] = Field(default_factory=list)
    median_speedup: float | None = None
    largest_size_speedup: float | None = None
    median_memory_reduction_pct: float | None = None
    below_resolution: int = 0
    regressions: list[str] = Field(default_factory=list)


class PerformanceEvaluation(BaseModel):
    """Saved Module 9 artifact."""

    specification_hash: str
    dimension: WorkloadDimension | None = None
    unsupported_reason: str | None = None
    workloads: list[PerformanceWorkload] = Field(default_factory=list)
    repetitions: int
    warmup: int
    reports: dict[str, PerformanceReport] = Field(default_factory=dict)
    rewrite_comparisons: list[PerformanceComparison] = Field(default_factory=list)
    fastest_at_largest_size: dict[str, list[str]] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
