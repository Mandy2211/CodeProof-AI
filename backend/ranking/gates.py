"""Stages 1-3: correctness, security and evidence-completeness gates.

A candidate cannot compensate for a confirmed correctness or security failure by being
faster or shorter: gates run before any scoring.
"""

from backend.schemas.ranking import CandidateMetrics, EligibilityDecision, RankingConfig

STRUCTURE_METRICS = ("sloc", "cyclomatic_complexity")
PERFORMANCE_METRICS = ("median_runtime_ms", "peak_memory_kb")


class EligibilityGate:
    def __init__(self, config: RankingConfig | None = None, minimum_verified_tests: int | None = None):
        self.config = config or RankingConfig()
        if minimum_verified_tests is not None:
            self.config = self.config.model_copy(update={"minimum_verified_tests": minimum_verified_tests})

    def evaluate(self, candidate: CandidateMetrics) -> EligibilityDecision:
        config = self.config
        rejected: list[str] = []
        review: list[str] = []
        insufficient: list[str] = []

        # Stage 1: correctness
        if candidate.confirmed_functional_failures > 0:
            rejected.append(f"{candidate.confirmed_functional_failures} confirmed functional failure test(s)")
        if getattr(candidate, "candidate_type", "original") == "rewrite":
            status = getattr(candidate, "rewrite_status", None)
            if status == "rejected":
                rejected.append("Rewrite rejected by Module 8 verification")
            elif status == "inconclusive":
                insufficient.append("Rewrite verification inconclusive (Module 8)")
        if config.hold_suspected_failures and getattr(candidate, "suspected_functional_failures", 0) > 0:
            review.append(f"{candidate.suspected_functional_failures} test(s) disagree with the reference on valid inputs")
        if getattr(candidate, "performance_output_mismatches", 0) > 0:
            review.append(f"Output differs from reference on {candidate.performance_output_mismatches} profiling workload(s)")
        if getattr(candidate, "unresolved_correctness_checks", 0) > 0:
            review.append(f"{candidate.unresolved_correctness_checks} unresolved correctness check(s)")
        if candidate.verified_tests < config.minimum_verified_tests:
            insufficient.append(
                f"Only {candidate.verified_tests} independently verified test(s) (policy minimum {config.minimum_verified_tests})"
            )

        # Stage 2: security
        security = candidate.security_status
        if security == "failed":
            rejected.append("Confirmed security violation")
        elif security == "review_required":
            review.append("Unresolved high-risk security finding")
        elif config.require_security and security in ("inconclusive", "missing"):
            insufficient.append("Security checks incomplete" if security == "inconclusive" else "No security evaluation")

        # Stage 3: evidence completeness
        for metric in STRUCTURE_METRICS:
            if getattr(candidate, metric, None) is None:
                insufficient.append(f"Missing structural metric: {metric}")
        if config.require_performance:
            if not getattr(candidate, "performance_complete", False):
                note = getattr(candidate, "performance_note", "")
                insufficient.append("Required performance workloads not completed" + (f" ({note})" if note else ""))
            else:
                for metric in PERFORMANCE_METRICS:
                    if getattr(candidate, metric, None) is None:
                        insufficient.append(f"Missing performance metric: {metric}")

        if rejected:
            status = "rejected"
        elif review:
            status = "review_required"
        elif insufficient:
            status = "insufficient_evidence"
        else:
            status = "eligible"
        return EligibilityDecision(candidate_id=candidate.candidate_id, status=status,
                                   rejected=rejected, review=review, insufficient=insufficient)
