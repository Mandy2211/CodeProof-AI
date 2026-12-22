"""Empirical growth estimation by curve fitting with leave-one-out validation.

Fits T(n) = a*f(n) + b (a >= 0) for several growth functions and picks the one with the
smallest leave-one-out error in log space. This is an empirical estimate, not a proof
of asymptotic complexity. Thresholds are heuristics.
"""

import math

import numpy as np

from backend.schemas.performance import ComplexityEstimate, PerformanceMeasurement


GROWTH_MODELS = {
    "O(1)": lambda n: np.zeros_like(n),
    "O(log n)": lambda n: np.log(n),
    "O(n)": lambda n: n,
    "O(n log n)": lambda n: n * np.log(n),
    "O(n^2)": lambda n: n ** 2,
    "O(n^3)": lambda n: n ** 3,
}
MIN_POINTS = 5
MIN_SIZE_RATIO = 10
AMBIGUITY_RATIO = 1.5
AMBIGUITY_MARGIN = 0.02
NOISE_FLOOR_MS = 0.01
_BAD_PREDICTION = 5.0


def _fit(feature: np.ndarray, times: np.ndarray) -> tuple[float, float] | None:
    """Least squares for T = a*f(n) + b with a >= 0 and b >= 0 (runtimes and fixed
    overheads cannot be negative). None if the model needs a negative slope."""
    if not feature.any():
        return 0.0, float(times.mean())
    design = np.column_stack([feature, np.ones_like(feature)])
    (a, b), *_ = np.linalg.lstsq(design, times, rcond=None)
    if b < 0:
        # Constrained optimum lies on b = 0: fit through the origin.
        a, b = float(feature @ times / (feature @ feature)), 0.0
    if a < 0:
        return None
    return float(a), float(b)


class ComplexityEstimator:
    def _loo_error(self, name: str, sizes: np.ndarray, times: np.ndarray) -> float:
        feature = GROWTH_MODELS[name](sizes).astype(float)
        # Scale features so lstsq is well conditioned (n^3 at n=10^4 is 10^12).
        scale = feature.max() or 1.0
        feature = feature / scale
        errors = []
        for held_out in range(len(sizes)):
            mask = np.arange(len(sizes)) != held_out
            params = _fit(feature[mask], times[mask])
            if params is None:
                return math.inf
            a, b = params
            predicted = a * feature[held_out] + b
            if predicted <= 0:
                errors.append(_BAD_PREDICTION)
            else:
                errors.append(abs(math.log(predicted) - math.log(times[held_out])))
        return float(np.mean(errors))

    @staticmethod
    def _effective_exponent(name: str, sizes: np.ndarray) -> float:
        """Log-log slope of the growth function itself over the measured sizes."""
        feature = GROWTH_MODELS[name](sizes).astype(float)
        if not feature.any() or (feature <= 0).any():
            return 0.0
        return float(np.polyfit(np.log(sizes), np.log(feature), 1)[0])

    def estimate(self, measurements: list[PerformanceMeasurement], family: str = "") -> ComplexityEstimate:
        valid = sorted(
            (
                m for m in measurements
                if m.status == "success" and m.median_runtime_ms and m.median_runtime_ms > 0
                and m.input_size > 1
            ),
            key=lambda m: m.input_size,
        )
        estimate = ComplexityEstimate(family=family, points_used=len(valid))
        if len(valid) < MIN_POINTS:
            estimate.reason = f"Need at least {MIN_POINTS} successful sizes (have {len(valid)})"
            return estimate
        if valid[-1].input_size / valid[0].input_size < MIN_SIZE_RATIO:
            estimate.reason = f"Size range spans less than {MIN_SIZE_RATIO}x"
            return estimate

        sizes = np.array([m.input_size for m in valid], dtype=float)
        times = np.array([m.median_runtime_ms for m in valid], dtype=float)

        slope, _ = np.polyfit(np.log(sizes), np.log(times), 1)
        estimate.empirical_exponent = round(float(slope), 3)

        errors = {name: self._loo_error(name, sizes, times) for name in GROWTH_MODELS}
        estimate.model_errors = {
            name: round(error, 4) for name, error in errors.items() if math.isfinite(error)
        }
        ranked = sorted(errors, key=errors.get)
        best = ranked[0]
        close = [
            name for name in ranked
            if errors[name] <= errors[best] * AMBIGUITY_RATIO + AMBIGUITY_MARGIN
        ]
        if len(close) > 1:
            # Timing noise can flip the LOO ranking between neighbouring models (e.g. n vs
            # n log n). Among the near-ties, prefer the model whose growth over the measured
            # range matches the observed log-log slope.
            effective = {name: self._effective_exponent(name, sizes) for name in close}
            close.sort(key=lambda name: (abs(effective[name] - slope), errors[name]))
            best = close[0]
        # The model whose growth best matches the observed slope, among all that fit.
        finite = [name for name in ranked if math.isfinite(errors[name])]
        nearest = min(finite, key=lambda name: abs(self._effective_exponent(name, sizes) - slope))
        estimate.estimated_growth = best
        estimate.runner_up = close[1] if len(close) > 1 else (nearest if nearest != best else ranked[1])
        # Flag disagreement between curve fitting and the observed slope as uncertainty.
        estimate.ambiguous = len(close) > 1 or nearest != best

        if times.max() < NOISE_FLOOR_MS:
            estimate.ambiguous = True
            estimate.reason = "Runtimes are below the timing noise floor"
        elif estimate.ambiguous:
            estimate.reason = f"{best} and {estimate.runner_up} fit almost equally well"
        return estimate
