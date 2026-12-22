"""Min-max normalization over the ELIGIBLE set only (rejected candidates would distort ranges).

Scores are relative to the current candidate set: a 0.9 in one evaluation is not
comparable to a 0.9 in another.
"""

METRIC_DIRECTIONS = {
    "median_runtime_ms": "min",
    "peak_memory_kb": "min",
    "sloc": "min",
    "cyclomatic_complexity": "min",
}


class MetricNormalizer:
    def __init__(self, metrics: list[str] | None = None, tolerances: dict[str, tuple[float, float]] | None = None):
        self.metrics = list(metrics or METRIC_DIRECTIONS)
        self.tolerances = tolerances or {}

    def normalize(self, candidates) -> dict[str, dict[str, float]]:
        result: dict[str, dict[str, float]] = {c.candidate_id: {} for c in candidates}
        for metric in self.metrics:
            direction = METRIC_DIRECTIONS.get(metric, "min")
            values = [float(getattr(c, metric)) for c in candidates]
            low, high = min(values), max(values)
            relative, absolute = self.tolerances.get(metric, (0.0, 0.0))
            spread_is_noise = (high - low) <= max(relative * max(abs(low), abs(high)), absolute)
            for candidate, value in zip(candidates, values):
                if high == low or spread_is_noise:
                    score = 1.0  # identical (or indistinguishable) values: no division by zero
                elif direction == "min":
                    score = (high - value) / (high - low)
                else:
                    score = (value - low) / (high - low)
                result[candidate.candidate_id][metric] = round(score, 6)
        return result
