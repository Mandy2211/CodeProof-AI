"""Module 9 engine: identical workloads, in-sandbox profiling, growth estimation, comparison."""

import hashlib
from collections import defaultdict
from dataclasses import dataclass

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.execution.orchestrator import REFERENCE_ID
from backend.execution.sandbox import DockerSandbox
from backend.performance.comparator import compare_performance
from backend.performance.complexity_estimator import NOISE_FLOOR_MS, ComplexityEstimator
from backend.performance.input_scaler import DynamicInputScaler, UnsupportedWorkload
from backend.performance.profiler import PerformanceProfiler
from backend.schemas.adversarial import AdversarialReport, ComparisonPolicy
from backend.schemas.execution import ExecutionConfig, ExecutionResult
from backend.schemas.oracle import OracleBundle
from backend.schemas.performance import PerformanceEvaluation, PerformanceReport
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


# Profiling needs more time per session and a full CPU: a fractional CPU quota causes
# throttling that shows up as large, random timing spikes.
PROFILING_CONFIG = ExecutionConfig(timeout_seconds=20, cpu_limit=1.0, memory_limit_mb=256)

LIMITATIONS = [
    "Runtimes are environment-dependent (Docker Desktop on this machine) and can be noisy.",
    "Memory is peak traced Python allocation (tracemalloc), not total process memory.",
    "Growth estimates are empirical curve fits over a few sizes, not formal Big-O proofs.",
    "Repeated calls assume deterministic, stateless functions.",
    "Only one scalable dimension (list, string or integer) is varied; others stay at seed values.",
]


@dataclass
class Implementation:
    source_code: str
    kind: str = "original"  # original | rewrite | reference
    parent_candidate_id: str | None = None


def _spec_hash(specification: SoftwareSpecification) -> str:
    return hashlib.sha256(specification.model_dump_json().encode("utf-8")).hexdigest()


class PerformanceEngine:
    def __init__(
        self,
        sandbox: DockerSandbox | None = None,
        scaler: DynamicInputScaler | None = None,
        estimator: ComplexityEstimator | None = None,
        policy: ComparisonPolicy | None = None,
        repetitions: int = 7,
        warmup: int = 2,
    ):
        self.sandbox = sandbox or DockerSandbox(config=PROFILING_CONFIG)
        self.profiler = PerformanceProfiler(self.sandbox)
        self.scaler = scaler or DynamicInputScaler()
        self.estimator = estimator or ComplexityEstimator()
        self.policy = policy
        self.repetitions = repetitions
        self.warmup = warmup

    def _matches(self, comparator, reference: ExecutionResult | None, result: ExecutionResult) -> bool | None:
        if reference is None or reference.status != "success" or result.status != "success":
            return None
        if reference.output is not None and result.output is not None:
            return comparator.equal(reference.output, result.output)
        if reference.output_digest and result.output_digest:
            if reference.output_digest == result.output_digest:
                return True
            # Large float outputs may differ only within tolerance: cannot tell from digests.
            return None if comparator.mode == "numeric_tolerance" else False
        return None

    def profile_implementation(
        self,
        implementation_id: str,
        implementation: Implementation,
        entry_point: str,
        workloads,
        reference_results: dict[str, ExecutionResult],
        comparator: OutputComparator,
    ) -> tuple[PerformanceReport, dict[str, ExecutionResult]]:
        report = PerformanceReport(
            implementation_id=implementation_id,
            kind=implementation.kind,
            parent_candidate_id=implementation.parent_candidate_id,
        )
        raw: dict[str, ExecutionResult] = {}
        stopped_families: dict[str, str] = {}

        for workload in sorted(workloads, key=lambda w: (w.family, w.input_size)):
            if workload.family in stopped_families:
                # Larger inputs would only hit the same limit again.
                measurement = self.profiler.to_measurement(
                    workload, ExecutionResult(status=stopped_families[workload.family])
                )
                measurement.status = f"skipped_after_{stopped_families[workload.family]}"
                report.measurements.append(measurement)
                report.failed_workloads += 1
                continue

            print(f"    {implementation_id}: {workload.workload_id}", flush=True)
            measurement, result = self.profiler.profile(
                implementation.source_code, entry_point, workload, self.repetitions, self.warmup
            )
            raw[workload.workload_id] = result
            if implementation.kind != "reference":
                measurement.output_matches_reference = self._matches(
                    comparator, reference_results.get(workload.workload_id), result
                )
                if measurement.output_matches_reference is False:
                    report.functional_mismatches += 1
            if measurement.status != "success":
                report.failed_workloads += 1
                if measurement.status in ("timeout", "resource_limit"):
                    stopped_families[workload.family] = measurement.status
            report.measurements.append(measurement)

        by_family = defaultdict(list)
        for measurement in report.measurements:
            by_family[measurement.family].append(measurement)
        report.complexity = {
            family: self.estimator.estimate(items, family) for family, items in by_family.items()
        }
        return report, raw

    def evaluate(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        test_suite: TestSuite,
        implementations: dict[str, Implementation],
        parameter: str | None = None,
        sizes: list[int] | None = None,
        families: list[str] | None = None,
        adversarial_report: AdversarialReport | None = None,
        include_reference: bool = True,
    ) -> PerformanceEvaluation:
        spec_hash = _spec_hash(specification)
        if test_suite.specification_hash != spec_hash or oracle.specification_hash != spec_hash:
            raise ValueError("Test suite / oracle specification mismatch")

        evaluation = PerformanceEvaluation(
            specification_hash=spec_hash,
            repetitions=self.repetitions,
            warmup=self.warmup,
            limitations=list(LIMITATIONS),
        )
        try:
            dimension = self.scaler.select_dimension(test_suite, parameter, sizes)
            workloads, warnings = self.scaler.generate(test_suite, dimension, families)
        except UnsupportedWorkload as error:
            evaluation.unsupported_reason = str(error)
            return evaluation
        evaluation.dimension = dimension
        evaluation.workloads = workloads
        evaluation.limitations.extend(warnings)

        policy = self.policy or (
            adversarial_report.comparison_policy if adversarial_report else suggest_policy(specification)
        )
        comparator = OutputComparator(policy)
        entry_point = specification.entry_point

        targets = dict(implementations)
        if include_reference:
            targets = {REFERENCE_ID: Implementation(oracle.reference.source_code, "reference"), **targets}

        reference_results: dict[str, ExecutionResult] = {}
        for index, (implementation_id, implementation) in enumerate(targets.items(), start=1):
            print(f"[{index}/{len(targets)}] Profiling {implementation_id} "
                  f"({len(workloads)} workloads)", flush=True)
            report, raw = self.profile_implementation(
                implementation_id, implementation, entry_point, workloads, reference_results, comparator
            )
            if implementation_id == REFERENCE_ID:
                reference_results = raw
            evaluation.reports[implementation_id] = report

        self._apply_eligibility(evaluation, adversarial_report)

        for implementation_id, report in evaluation.reports.items():
            parent = report.parent_candidate_id
            if report.kind == "rewrite" and parent in evaluation.reports:
                evaluation.rewrite_comparisons.append(
                    compare_performance(evaluation.reports[parent], report)
                )

        evaluation.fastest_at_largest_size = self._fastest(evaluation)
        return evaluation

    @staticmethod
    def _apply_eligibility(evaluation: PerformanceEvaluation, adversarial_report: AdversarialReport | None) -> None:
        for implementation_id, report in evaluation.reports.items():
            if report.kind == "reference":
                report.eligible = False
                report.ineligibility_reasons.append("reference implementation")
                continue
            if report.functional_mismatches:
                report.ineligibility_reasons.append(
                    f"output differs from reference on {report.functional_mismatches} workload(s)"
                )
            source_id = report.parent_candidate_id or implementation_id
            if adversarial_report is not None:
                reliability = adversarial_report.metrics.per_candidate.get(source_id)
                if reliability and (reliability.confirmed_failure_tests or reliability.suspected_failure_tests):
                    report.ineligibility_reasons.append(
                        f"Module 6: {reliability.confirmed_failure_tests} confirmed / "
                        f"{reliability.suspected_failure_tests} suspected failure test(s)"
                    )
            report.eligible = not report.ineligibility_reasons

    @staticmethod
    def _fastest(evaluation: PerformanceEvaluation) -> dict[str, list[str]]:
        """Per family: eligible implementations ranked by median runtime at the largest
        size where at least one eligible implementation succeeded."""
        result: dict[str, list[str]] = {}
        families = {w.family for w in evaluation.workloads}
        for family in sorted(families):
            rows = [
                (m.input_size, m.median_runtime_ms, implementation_id)
                for implementation_id, report in evaluation.reports.items() if report.eligible
                for m in report.measurements
                if m.family == family and m.status == "success" and m.median_runtime_ms is not None
            ]
            if not rows:
                continue
            largest = max(size for size, _, _ in rows)
            ranked = sorted((runtime, iid) for size, runtime, iid in rows if size == largest)
            if len(ranked) > 1 and ranked[-1][0] < NOISE_FLOOR_MS:
                evaluation.notes.append(
                    f"No fastest ranking for '{family}': every eligible runtime at n={largest} is below "
                    f"timing resolution (<{NOISE_FLOOR_MS} ms); differences are timer noise."
                )
                continue
            result[f"{family}_n{largest}"] = [iid for _, iid in ranked]
        return result
