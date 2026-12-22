"""Pydantic schemas for Module 6: Differential & Adaptive Adversarial Testing."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from backend.schemas.execution import TestExecutionRecord


FailureType = Literal[
    "output_mismatch",
    "exception_mismatch",
    "timeout",
    "resource_limit",
    "property_violation",
    "input_mutation",
    "serialization_error",
]

Confidence = Literal["confirmed", "suspected", "inconclusive"]


class ComparisonPolicy(BaseModel):
    """How two outputs are compared. Should follow from the (reviewed) specification."""

    mode: Literal["exact", "unordered", "numeric_tolerance"] = "exact"
    relative_tolerance: float = Field(default=1e-9, ge=0)
    absolute_tolerance: float = Field(default=1e-12, ge=0)
    reason: str = ""


class TestEvidence(BaseModel):
    """Independent evidence available for one test input.

    Nothing here may come solely from the LLM-generated reference.
    """

    __test__ = False  # not a pytest test class

    input_verified: bool = False
    expected_output_verified: bool = False
    expected_output: Any = None
    reference_verified: bool = False
    no_mutation_required: bool = False
    timeout_is_requirement: bool = False
    verified_property_ids: set[str] = Field(default_factory=set)
    source: str = ""


class FailureEvidence(BaseModel):
    """One observed behavioural difference of a candidate, with its evidence level."""

    test_id: str
    candidate_id: str
    failure_type: FailureType
    confidence: Confidence
    original_input: dict[str, Any]
    expected: Any = None
    actual: Any = None
    property_id: str | None = None
    explanation: str = ""
    compared_against: Literal["verified_expected", "reference", "property"] = "reference"

    # Filled in by reproduction / minimization.
    reproduced: bool | None = None
    minimized_input: dict[str, Any] | None = None
    minimized_confidence: Confidence | None = None
    original_complexity: float | None = None
    minimized_complexity: float | None = None
    minimization_attempts: int = 0


class AdversarialInput(BaseModel):
    """One candidate-aware test input proposed by the LLM."""

    inputs: dict[str, Any]
    rationale: str = ""
    targeted_weakness: str = ""
    target_candidates: list[str] = Field(default_factory=list)


class AdversarialBatch(BaseModel):
    """Container used to validate the adversarial generator's JSON response."""

    tests: list[AdversarialInput]


class CandidateReliability(BaseModel):
    """Per-candidate reliability evidence."""

    tests_executed: int = 0
    comparable_tests: int = 0
    status_counts: dict[str, int] = Field(default_factory=dict)
    confirmed_failure_tests: int = 0
    suspected_failure_tests: int = 0
    inconclusive_failure_tests: int = 0
    verified_tests: int = 0
    # None when nothing could be verified: absence of evidence is not reliability.
    confirmed_break_rate: float | None = None
    reference_disagreement_rate: float | None = None
    failure_types: dict[str, int] = Field(default_factory=dict)


class ReliabilityMetrics(BaseModel):
    """Aggregate reliability metrics for one adversarial evaluation."""

    candidates_evaluated: int
    total_tests: int
    baseline_tests: int
    adaptive_tests: int
    failure_discovery_rate: float | None = None
    disagreement_rate: float | None = None
    mean_counterexample_reduction: float | None = None
    failures_by_confidence: dict[str, int] = Field(default_factory=dict)
    per_candidate: dict[str, CandidateReliability] = Field(default_factory=dict)
    reference_failures: int = 0


class AdaptiveRunResult(BaseModel):
    """Output of the adaptive testing loop (before minimization and metrics)."""

    records: list[TestExecutionRecord]
    failures: list[FailureEvidence]
    adaptive_test_ids: list[str] = Field(default_factory=list)
    verified_pairs: list[tuple[str, str]] = Field(default_factory=list)
    rounds_completed: int = 0
    llm_calls: int = 0
    llm_inputs_accepted: int = 0
    mutation_inputs_accepted: int = 0
    inputs_rejected: int = 0
    warnings: list[str] = Field(default_factory=list)


class AdversarialReport(BaseModel):
    """Saved Module 6 artifact: reproducible failure evidence and reliability metrics."""

    specification_hash: str
    candidate_ids: list[str]
    comparison_policy: ComparisonPolicy
    generation_model: str | None = None
    rounds_requested: int
    tests_per_round: int
    run: AdaptiveRunResult
    metrics: ReliabilityMetrics
    limitations: list[str] = Field(default_factory=list)
