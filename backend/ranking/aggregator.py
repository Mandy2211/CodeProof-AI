"""Metric aggregation adapter: Modules 6-10 artifacts -> CandidateMetrics.

- Correctness comes from Module 6. An accepted rewrite inherits its parent's evidence
  because Module 8 showed equivalence on the regression suite (bugs included), so a
  parent's confirmed failures are carried forward, never washed away.
- Runtime and memory come from ONE shared representative workload in Module 9
  (largest size of the first workload family); every ranked implementation must have
  completed the full workload suite.
"""

import hashlib
from dataclasses import dataclass

from backend.quality.analyzer import CodeQualityAnalyzer
from backend.schemas.adversarial import AdversarialReport
from backend.schemas.performance import PerformanceEvaluation
from backend.schemas.quality import QualityReport
from backend.schemas.ranking import CandidateMetrics
from backend.schemas.security import SecurityEvaluation
from backend.schemas.simplification import RewriteEvaluation, SimplificationEvaluation


@dataclass
class CandidateInfo:
    source_code: str
    model_name: str = "unknown"
    candidate_type: str = "original"
    parent_candidate_id: str | None = None


def rewrite_evaluations(simplification: SimplificationEvaluation | None) -> dict[str, RewriteEvaluation]:
    if simplification is None:
        return {}
    return {e.rewrite.rewrite_id: e for report in simplification.reports.values() for e in report.evaluations}


def representative_workload(performance: PerformanceEvaluation | None) -> str | None:
    if performance is None or not performance.workloads:
        return None
    family = performance.workloads[0].family
    largest = max((w for w in performance.workloads if w.family == family), key=lambda w: w.input_size)
    return largest.workload_id


def rewrite_speedups(performance: PerformanceEvaluation | None) -> dict[str, float | None]:
    if performance is None:
        return {}
    return {c.other_id: c.largest_size_speedup if c.largest_size_speedup is not None else c.median_speedup
            for c in performance.rewrite_comparisons}


def build_candidate_metrics(
    infos: dict[str, CandidateInfo],
    adversarial: AdversarialReport | None = None,
    quality: dict[str, QualityReport] | None = None,
    simplification: SimplificationEvaluation | None = None,
    performance: PerformanceEvaluation | None = None,
    security: SecurityEvaluation | None = None,
    include_rejected_rewrites: bool = True,
) -> list[CandidateMetrics]:
    infos = dict(infos)
    rewrites = rewrite_evaluations(simplification)
    if include_rejected_rewrites:
        for rewrite_id, evaluation in rewrites.items():
            if rewrite_id not in infos:
                parent = infos.get(evaluation.rewrite.original_candidate_id)
                infos[rewrite_id] = CandidateInfo(
                    evaluation.rewrite.source_code,
                    f"{parent.model_name if parent else 'unknown'} + {evaluation.rewrite.strategy} rewrite",
                    "rewrite", evaluation.rewrite.original_candidate_id)

    quality = dict(quality or {})
    analyzer = CodeQualityAnalyzer(use_ruff=False)
    workload_id = representative_workload(performance)
    per_candidate = adversarial.metrics.per_candidate if adversarial else {}

    results: list[CandidateMetrics] = []
    for cid, info in infos.items():
        m = CandidateMetrics(candidate_id=cid, model_name=info.model_name,
                             candidate_type="rewrite" if info.candidate_type == "rewrite" else "original",
                             parent_candidate_id=info.parent_candidate_id)

        # Correctness
        source_id = info.parent_candidate_id if m.candidate_type == "rewrite" else cid
        reliability = per_candidate.get(source_id or "")
        if m.candidate_type == "rewrite":
            evaluation = rewrites.get(cid)
            m.rewrite_status = evaluation.status if evaluation else "unknown"
            m.rewrite_reasons = list(evaluation.reasons) if evaluation else []
        if reliability is not None and (m.candidate_type == "original" or m.rewrite_status == "provisionally_accepted"):
            m.verified_tests = reliability.verified_tests
            m.confirmed_functional_failures = reliability.confirmed_failure_tests
            m.passed_verified_tests = max(0, reliability.verified_tests - reliability.confirmed_failure_tests)
            m.suspected_functional_failures = reliability.suspected_failure_tests
            m.correctness_source = "module6" if m.candidate_type == "original" else f"inherited:{source_id}"
            if reliability.inconclusive_failure_tests:
                m.notes.append(f"{reliability.inconclusive_failure_tests} inconclusive difference(s) (unverified inputs)")
        elif adversarial is None:
            m.notes.append("No Module 6 report: correctness evidence missing")

        # Structure
        report = quality.get(cid)
        if report is None or report.source_hash != hashlib.sha256(info.source_code.encode("utf-8")).hexdigest():
            report = analyzer.analyze(info.source_code, cid)
            quality[cid] = report
        if report.complexity is not None:
            m.sloc = report.complexity.sloc
            m.cyclomatic_complexity = report.complexity.maximum_cyclomatic_complexity
            m.maintainability_index = report.complexity.maintainability_index
        if report.ast_metrics is not None:
            m.ast_nodes = report.ast_metrics.total_nodes

        # Performance
        perf = performance.reports.get(cid) if performance else None
        if performance is None:
            m.performance_note = "no Module 9 report"
        elif workload_id is None:
            m.performance_note = performance.unsupported_reason or "no profiling workloads"
        elif perf is None:
            m.performance_note = "not profiled"
        else:
            m.representative_workload = workload_id
            m.performance_output_mismatches = perf.functional_mismatches
            failed = [f"{x.workload_id}: {x.status}" for x in perf.measurements if x.status != "success"]
            m.performance_complete = bool(perf.measurements) and not failed
            if failed:
                m.performance_note = "; ".join(failed[:3])
            chosen = next((x for x in perf.measurements if x.workload_id == workload_id), None)
            if chosen is not None and chosen.status == "success":
                m.median_runtime_ms = chosen.median_runtime_ms
                m.peak_memory_kb = chosen.peak_python_memory_kb

        # Security
        sec = security.reports.get(cid) if security else None
        if sec is not None:
            m.security_status = sec.decision
            m.security_reasons = list(sec.reasons)
        results.append(m)
    return results
