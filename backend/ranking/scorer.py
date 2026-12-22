"""Stage 5: configurable preference-aware score. Correctness and security are gates,
never compensable score dimensions."""

import math

from backend.schemas.ranking import DEFAULT_WEIGHTS


def validate_weights(weights: dict[str, float] | None, objectives: list[str] | None = None) -> dict[str, float]:
    """Return weights restricted to ``objectives`` and re-normalized to sum to 1."""
    weights = dict(DEFAULT_WEIGHTS if weights is None else weights)
    unknown = set(weights) - set(DEFAULT_WEIGHTS)
    if unknown:
        raise ValueError(f"Unsupported metric weights: {sorted(unknown)}")
    for name, value in weights.items():
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Weight for {name} must be a finite non-negative number")
    objectives = objectives or list(DEFAULT_WEIGHTS)
    kept = {name: float(weights.get(name, 0.0)) for name in objectives}
    total = sum(kept.values())
    if total <= 0:
        raise ValueError("At least one active objective needs a positive weight")
    return {name: value / total for name, value in kept.items()}


class WeightedScorer:
    def __init__(self, weights: dict[str, float] | None = None, objectives: list[str] | None = None):
        self.weights = validate_weights(weights, objectives)

    def score(self, normalized: dict[str, float]) -> float:
        return round(100 * sum(weight * normalized[name] for name, weight in self.weights.items()), 2)
