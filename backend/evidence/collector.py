"""Turn module reports into concrete, reproducible evidence records and research metrics.

No performance 'failures' are recorded: being slower than another candidate is not a
failure without an explicit performance requirement and a measurement protocol.
"""

import statistics
import uuid

from backend.evidence.reproducibility import hash_source
from backend.schemas.adversarial import AdversarialReport
from backend.schemas.evidence import EvidenceRecord, ResearchMetrics
from backend.schemas.performance import PerformanceEvaluation
from backend.schemas.security import SecurityEvaluation
from backend.schemas.simplification import SimplificationEvaluation

_ORIGIN = {
    "verified_expected": "user-provided expected output",
    "property": "reviewed Module 3 property",
    "reference": "Module 3 reference implementation (provisional)",
}


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


class EvidenceCollector:
    def __init__(self, evaluation_id: str, sources: dict[str, str], max_per_candidate: int = 25,
                 property_texts: dict[str, str] | None = None):
        self.property_texts = property_texts or {}
        self.evaluation_id = evaluation_id
        self.sources = sources
        self.max_per_candidate = max_per_candidate

    def _hash(self, candidate_id: str) -> str:
        return hash_source(self.sources.get(candidate_id, ""))

    def collect_functional(self, report: AdversarialReport | None) -> list[EvidenceRecord]:
        if report is None:
            return []
        adaptive = set(report.run.adaptive_test_ids)
        rank = {"confirmed": 0, "suspected": 1}
        failures = sorted((f for f in report.run.failures if f.confidence in rank),
                          key=lambda f: (rank[f.confidence], f.minimized_input is None))
        records, counts = [], {}
        for f in failures:
            if counts.get(f.candidate_id, 0) >= self.max_per_candidate:
                continue
            counts[f.candidate_id] = counts.get(f.candidate_id, 0) + 1
            records.append(EvidenceRecord(
                evidence_id=_new_id(), evaluation_id=self.evaluation_id, candidate_id=f.candidate_id,
                source_code_hash=self._hash(f.candidate_id), failure_type="functional", confidence=f.confidence,
                requirement_id=f.property_id, requirement=self.property_texts.get(f.property_id or ""),
                discovery_method=(
                    "adaptive adversarial testing" if f.test_id in adaptive else "baseline differential testing"
                ) + f" ({f.failure_type})",
                original_input=f.original_input, minimized_input=f.minimized_input,
                expected_output=f.expected, actual_output=f.actual,
                oracle_origin=_ORIGIN.get(f.compared_against, f.compared_against),
                reproduced=f.reproduced, description=f.explanation,
            ))
        return records

    def collect_security(self, evaluation: SecurityEvaluation | None) -> list[EvidenceRecord]:
        if evaluation is None:
            return []
        properties = {p.property_id: p for p in evaluation.threat_model.security_properties}
        records = []
        for cid, report in evaluation.reports.items():
            for finding in report.findings:
                if finding.source != "dynamic_security_test" or finding.status not in ("confirmed", "suspected"):
                    continue
                prop = properties.get(finding.rule_id)
                records.append(EvidenceRecord(
                    evidence_id=_new_id(), evaluation_id=self.evaluation_id, candidate_id=cid,
                    source_code_hash=report.source_hash, failure_type="security", confidence=finding.status,
                    severity=finding.severity, requirement_id=finding.rule_id,
                    requirement=(prop.requirement or prop.description) if prop else None,
                    discovery_method="dynamic security testing",
                    original_input=finding.evidence.get("inputs", {}),
                    expected_output=finding.evidence.get("expected"), actual_output=finding.evidence.get("actual"),
                    oracle_origin=f"{finding.evidence.get('origin', 'unknown')}; {finding.evidence.get('expectation_source', '')}",
                    reproduced=None, description=finding.description,
                ))
        return records

    def collect_regressions(self, simplification: SimplificationEvaluation | None) -> list[EvidenceRecord]:
        if simplification is None:
            return []
        records = []
        for report in simplification.reports.values():
            for evaluation in report.evaluations:
                verification = evaluation.verification
                if verification is None:
                    continue
                rid = evaluation.rewrite.rewrite_id
                code_hash = hash_source(evaluation.rewrite.source_code)
                for failure in verification.failures:
                    records.append(EvidenceRecord(
                        evidence_id=_new_id(), evaluation_id=self.evaluation_id, candidate_id=rid,
                        source_code_hash=code_hash, failure_type="regression", confidence="confirmed",
                        discovery_method=f"simplification regression suite ({failure.source or 'test'})",
                        original_input=failure.inputs, expected_output=failure.original_output,
                        actual_output=failure.rewritten_output,
                        oracle_origin="behaviour of the original implementation"
                                      + (" (rewrite matches reference: possible repair)" if failure.possible_repair else ""),
                        reproduced=None, description=failure.reason,
                    ))
                for item in verification.property_regressions:
                    records.append(EvidenceRecord(
                        evidence_id=_new_id(), evaluation_id=self.evaluation_id, candidate_id=rid,
                        source_code_hash=code_hash, failure_type="regression", confidence="confirmed",
                        discovery_method="property re-check", oracle_origin="Module 3 property the original passed",
                        description=item,
                    ))
        return records

    def collect_all(self, adversarial, security, simplification) -> list[EvidenceRecord]:
        return [*self.collect_functional(adversarial), *self.collect_security(security),
                *self.collect_regressions(simplification)]


def _rate(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator * 100, 1) if denominator else None


def compute_research_metrics(
    implementations: list[str],
    adversarial: AdversarialReport | None,
    simplification: SimplificationEvaluation | None,
    performance: PerformanceEvaluation | None,
    security: SecurityEvaluation | None,
) -> ResearchMetrics:
    metrics = ResearchMetrics(implementations_evaluated=len(implementations))
    if adversarial is not None:
        per = adversarial.metrics.per_candidate
        metrics.verified_failure_discovery_rate = _rate(sum(r.confirmed_failure_tests > 0 for r in per.values()), len(per))
        signatures = {(f.candidate_id, f.failure_type, f.property_id) for f in adversarial.run.failures
                      if f.confidence == "confirmed"}
        executed = adversarial.metrics.total_tests * max(1, len(adversarial.candidate_ids))
        metrics.adversarial_testing_yield = round(len(signatures) / executed, 4) if executed else None
        metrics.counterexample_reduction = adversarial.metrics.mean_counterexample_reduction
        attempted = [f for f in adversarial.run.failures if f.reproduced is not None]
        metrics.reproduction_rate = _rate(sum(bool(f.reproduced) for f in attempted), len(attempted))
    if security is not None:
        reports = list(security.reports.values())
        metrics.security_violation_discovery_rate = _rate(sum(r.decision == "failed" for r in reports), len(reports))
        rewrites = [r for r in reports if r.kind == "rewrite"]
        metrics.security_regression_rate = _rate(
            sum(bool(r.regression and r.regression.newly_failing_tests and r.decision == "failed") for r in rewrites),
            len(rewrites))
    if simplification is not None:
        evaluations = [e for report in simplification.reports.values() for e in report.evaluations]
        accepted = [e for e in evaluations if e.status == "provisionally_accepted"]
        metrics.simplification_acceptance_rate = _rate(len(accepted), len(evaluations))
        reductions = [e.structure.sloc_reduction_pct for e in accepted if e.structure is not None]
        metrics.median_sloc_reduction_pct = round(statistics.median(reductions), 1) if reductions else None
    if performance is not None:
        speedups = [c.median_speedup for c in performance.rewrite_comparisons if c.median_speedup is not None]
        memory = [c.median_memory_reduction_pct for c in performance.rewrite_comparisons
                  if c.median_memory_reduction_pct is not None]
        metrics.median_runtime_speedup = round(statistics.median(speedups), 3) if speedups else None
        metrics.median_memory_reduction_pct = round(statistics.median(memory), 1) if memory else None
    return metrics
