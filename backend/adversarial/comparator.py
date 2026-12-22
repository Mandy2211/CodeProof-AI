"""Output comparison policies used by differential testing."""

import math
from typing import Any

from backend.schemas.adversarial import ComparisonPolicy
from backend.schemas.specification import SoftwareSpecification


_FLOAT_HINTS = ("float", "decimal", "double", "real", "number")


def _is_number(value: Any) -> bool:
    return type(value) in (int, float)


class OutputComparator:
    """Compares JSON-compatible outputs under a ComparisonPolicy.

    - exact: same JSON types and values (True != 1, 1 != 1.0); dict key order ignored.
    - unordered: like exact, but lists compare as multisets (recursively).
    - numeric_tolerance: like exact, but numbers compare with math.isclose.
    """

    def __init__(self, policy: ComparisonPolicy | None = None):
        self.policy = policy or ComparisonPolicy()

    @property
    def mode(self) -> str:
        return self.policy.mode

    def equal(self, expected: Any, actual: Any) -> bool:
        return self._equal(expected, actual)

    def _equal(self, expected: Any, actual: Any) -> bool:
        if (
            self.mode == "numeric_tolerance"
            and _is_number(expected)
            and _is_number(actual)
        ):
            if not (math.isfinite(expected) and math.isfinite(actual)):
                return expected == actual
            return math.isclose(
                expected,
                actual,
                rel_tol=self.policy.relative_tolerance,
                abs_tol=self.policy.absolute_tolerance,
            )

        if type(expected) is not type(actual):
            return False

        if isinstance(expected, dict):
            return set(expected) == set(actual) and all(
                self._equal(expected[key], actual[key]) for key in expected
            )

        if isinstance(expected, list):
            if len(expected) != len(actual):
                return False
            if self.mode == "unordered":
                return self._multiset_equal(expected, actual)
            return all(self._equal(a, b) for a, b in zip(expected, actual))

        return expected == actual

    def _multiset_equal(self, expected: list, actual: list) -> bool:
        remaining = list(actual)
        for item in expected:
            for index, other in enumerate(remaining):
                if self._equal(item, other):
                    del remaining[index]
                    break
            else:
                return False
        return not remaining


def suggest_policy(specification: SoftwareSpecification) -> ComparisonPolicy:
    """Suggest a comparison policy from the specification's return type.

    Floating-point results get a numeric tolerance (different but valid evaluation
    orders produce tiny differences). Unordered comparison is never auto-selected:
    order significance must be stated explicitly.
    """
    return_type = specification.return_type.lower()
    if any(hint in return_type for hint in _FLOAT_HINTS):
        return ComparisonPolicy(
            mode="numeric_tolerance",
            relative_tolerance=1e-9,
            absolute_tolerance=1e-9,
            reason=f"Return type '{specification.return_type}' is floating-point",
        )
    return ComparisonPolicy(mode="exact", reason="Default exact comparison")
