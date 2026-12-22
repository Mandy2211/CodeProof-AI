"""Stage 4: noise-aware Pareto frontier (all objectives minimized). O(N^2 M)."""

OBJECTIVES = ["median_runtime_ms", "peak_memory_kb", "sloc", "cyclomatic_complexity"]


class ParetoOptimizer:
    def __init__(self, objectives: list[str] | None = None,
                 tolerances: dict[str, tuple[float, float]] | None = None):
        """tolerances: metric -> (relative, absolute). Differences within
        max(relative * max(|a|, |b|), absolute) are ties, so tiny timing noise does
        not establish dominance."""
        self.objectives = list(objectives or OBJECTIVES)
        self.tolerances = tolerances or {}

    def compare(self, metric: str, a: float, b: float) -> int:
        """-1 if a is meaningfully better (lower), 1 if worse, 0 if tied."""
        relative, absolute = self.tolerances.get(metric, (0.0, 0.0))
        tolerance = max(relative * max(abs(a), abs(b)), absolute)
        if a < b - tolerance:
            return -1
        if a > b + tolerance:
            return 1
        return 0

    def dominates(self, a, b) -> bool:
        results = [self.compare(m, getattr(a, m), getattr(b, m)) for m in self.objectives]
        return all(r <= 0 for r in results) and any(r < 0 for r in results)

    def dominated_by(self, candidate, candidates) -> list[str]:
        return [other.candidate_id for other in candidates
                if other is not candidate and self.dominates(other, candidate)]

    def frontier(self, candidates) -> list:
        return [c for c in candidates if not self.dominated_by(c, candidates)]
