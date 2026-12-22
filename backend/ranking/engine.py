"""Module 11 ranking: gates -> Pareto frontier -> preference score -> recommendation.

Deterministic and reproducible: the same metrics and config always give the same result.
If no candidate is eligible, no winner is forced.
"""

from backend.ranking.gates import EligibilityGate
from backend.ranking.normalizer import MetricNormalizer
from backend.ranking.pareto import OBJECTIVES, ParetoOptimizer
from backend.ranking.recommendation import RecommendationGenerator
from backend.ranking.scorer import WeightedScorer
from backend.schemas.ranking import CandidateMetrics, RankedCandidate, RankingConfig, RankingReport


class RankingEngine:
    def __init__(self, config: RankingConfig | None = None, weights: dict[str, float] | None = None):
        self.config = config or RankingConfig()
        if weights is not None:
            self.config = self.config.model_copy(update={"weights": dict(weights)})

    def tolerances(self) -> dict[str, tuple[float, float]]:
        c = self.config
        return {
            "median_runtime_ms": (c.runtime_relative_tolerance, c.runtime_noise_floor_ms),
            "peak_memory_kb": (c.memory_relative_tolerance, c.memory_absolute_tolerance_kb),
        }

    def rank(self, candidates: list[CandidateMetrics], speedups: dict[str, float | None] | None = None) -> RankingReport:
        objectives = list(OBJECTIVES) if self.config.require_performance else ["sloc", "cyclomatic_complexity"]
        scorer = WeightedScorer(self.config.weights, objectives)  # validates weights first
        gate = EligibilityGate(self.config)
        decisions = {c.candidate_id: gate.evaluate(c) for c in candidates}
        eligible = [c for c in candidates if decisions[c.candidate_id].status == "eligible"]

        report = RankingReport(
            config=self.config, objectives=objectives, effective_weights=scorer.weights,
            candidates={c.candidate_id: c for c in candidates}, decisions=decisions,
            eligible=[c.candidate_id for c in eligible],
        )
        if not self.config.require_performance:
            report.notes.append("Performance not required: ranking uses structural objectives only.")
        if not eligible:
            report.notes.append("No candidate passed the eligibility gates; no recommendation is made.")
            report.recommendation = RecommendationGenerator().generate(report, speedups)
            return report

        pareto = ParetoOptimizer(objectives, self.tolerances())
        frontier_ids = {c.candidate_id for c in pareto.frontier(eligible)}
        normalized = MetricNormalizer(objectives, self.tolerances()).normalize(eligible)
        rows = []
        for candidate in eligible:
            rows.append(RankedCandidate(
                candidate_id=candidate.candidate_id, rank=0,
                score=scorer.score(normalized[candidate.candidate_id]),
                pareto_optimal=candidate.candidate_id in frontier_ids,
                dominated_by=pareto.dominated_by(candidate, eligible),
                normalized=normalized[candidate.candidate_id],
            ))
        # Pareto-optimal first, then score, then a stable tie-break.
        rows.sort(key=lambda r: (not r.pareto_optimal, -r.score, r.candidate_id))
        for rank, row in enumerate(rows, start=1):
            row.rank = rank
        report.ranked = rows
        report.frontier = [r.candidate_id for r in rows if r.pareto_optimal]
        report.recommended_candidate_id = rows[0].candidate_id
        if len(report.frontier) > 1:
            report.notes.append(f"{len(report.frontier)} Pareto-optimal candidates; the preference weights decide between them.")
        report.recommendation = RecommendationGenerator().generate(report, speedups)
        return report
