"""Reliability and break-rate metrics for Module 6."""

import json
from collections import Counter, defaultdict

from backend.execution.orchestrator import REFERENCE_ID
from backend.schemas.adversarial import (
    CandidateReliability,
    FailureEvidence,
    ReliabilityMetrics,
)
from backend.schemas.execution import ExecutionResult, TestExecutionRecord


def behaviour_signature(result: ExecutionResult) -> str | None:
    """Observable behaviour of one execution; None if the sandbox itself failed."""
    if result.status == "sandbox_error":
        return None
    return json.dumps(
        {
            "status": result.status,
            "output": result.output if result.status == "success" else None,
            "error_type": result.error_type if result.status == "runtime_error" else None,
            "input_mutated": result.input_mutated,
        },
        sort_keys=True,
        default=repr,
    )


def distinct_behaviours(record: TestExecutionRecord) -> int:
    """Number of distinct candidate behaviours on a record (reference excluded)."""
    signatures = {behaviour_signature(result) for result in record.candidates.values()}
    signatures.discard(None)
    return len(signatures)


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def calculate_metrics(
    records: list[TestExecutionRecord],
    failures: list[FailureEvidence],
    verified_pairs: set[tuple[str, str]] | list | None = None,
    adaptive_test_ids: set[str] | list | None = None,
) -> ReliabilityMetrics:
    """Compute metrics. Rates whose evidence base is empty are None, never 0."""
    verified_pairs = {tuple(pair) for pair in (verified_pairs or [])}
    adaptive_ids = set(adaptive_test_ids or [])

    failure_tests: dict[tuple[str, str], set[str]] = defaultdict(set)
    failure_types: dict[str, Counter] = defaultdict(Counter)
    for failure in failures:
        failure_tests[(failure.candidate_id, failure.confidence)].add(failure.test_id)
        failure_types[failure.candidate_id][failure.failure_type] += 1

    candidate_ids = sorted({cid for record in records for cid in record.candidates})
    per_candidate: dict[str, CandidateReliability] = {}

    for candidate_id in candidate_ids:
        statuses: Counter = Counter()
        executed = comparable = verified = 0
        for record in records:
            result = record.candidates.get(candidate_id)
            if result is None:
                continue
            executed += 1
            statuses[result.status] += 1
            if result.status != "sandbox_error" and record.reference.status != "sandbox_error":
                comparable += 1
            if (candidate_id, record.test_id) in verified_pairs:
                verified += 1

        confirmed = failure_tests[(candidate_id, "confirmed")]
        suspected = failure_tests[(candidate_id, "suspected")] - confirmed
        inconclusive = failure_tests[(candidate_id, "inconclusive")] - confirmed - suspected
        verified_confirmed = {
            test_id for test_id in confirmed if (candidate_id, test_id) in verified_pairs
        }
        disagreeing = {
            failure.test_id
            for failure in failures
            if failure.candidate_id == candidate_id
            and failure.compared_against == "reference"
        }

        per_candidate[candidate_id] = CandidateReliability(
            tests_executed=executed,
            comparable_tests=comparable,
            status_counts=dict(statuses),
            confirmed_failure_tests=len(confirmed),
            suspected_failure_tests=len(suspected),
            inconclusive_failure_tests=len(inconclusive),
            verified_tests=verified,
            confirmed_break_rate=_rate(len(verified_confirmed), verified),
            reference_disagreement_rate=_rate(len(disagreeing), comparable),
            failure_types=dict(failure_types[candidate_id]),
        )

    any_verified = bool(verified_pairs)
    failing_candidates = sum(
        1 for metrics in per_candidate.values() if metrics.confirmed_failure_tests
    )

    comparable_records = [
        record for record in records
        if sum(
            behaviour_signature(result) is not None
            for result in record.candidates.values()
        ) >= 2
    ]
    disagreeing_records = [
        record for record in comparable_records if distinct_behaviours(record) > 1
    ]

    reductions = [
        (failure.original_complexity - failure.minimized_complexity)
        / failure.original_complexity * 100
        for failure in failures
        if failure.minimized_input is not None
        and failure.original_complexity
        and failure.minimized_complexity is not None
    ]

    return ReliabilityMetrics(
        candidates_evaluated=len(candidate_ids),
        total_tests=len(records),
        baseline_tests=sum(1 for r in records if r.test_id not in adaptive_ids),
        adaptive_tests=sum(1 for r in records if r.test_id in adaptive_ids),
        failure_discovery_rate=(
            _rate(failing_candidates, len(candidate_ids)) if any_verified else None
        ),
        disagreement_rate=(
            _rate(len(disagreeing_records), len(comparable_records))
            if len(candidate_ids) >= 2
            else None
        ),
        mean_counterexample_reduction=(
            sum(reductions) / len(reductions) if reductions else None
        ),
        failures_by_confidence=dict(
            Counter(f.confidence for f in failures if f.candidate_id != REFERENCE_ID)
        ),
        per_candidate=per_candidate,
        reference_failures=sum(1 for f in failures if f.candidate_id == REFERENCE_ID),
    )
