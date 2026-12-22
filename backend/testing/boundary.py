"""Deterministic one-at-a-time boundary value generator (Module 4)."""

import copy
import math
from typing import Any

from backend.schemas.test_suite import InputDomain


class BoundaryGenerator:
    """Generates boundary values for recursive InputDomain definitions."""

    def values(self, domain: InputDomain) -> list[Any]:
        kind = domain.data_type

        if kind in ("integer", "float"):
            low = domain.min_value if domain.min_value is not None else -1000
            high = domain.max_value if domain.max_value is not None else 1000

            if kind == "integer":
                low_int, high_int = int(low), int(high)
                candidates: list[Any] = [
                    low_int,
                    low_int + 1,
                    0,
                    high_int - 1,
                    high_int,
                ]
                return list(
                    dict.fromkeys(
                        value for value in candidates if low_int <= value <= high_int
                    )
                )

            low_f, high_f = float(low), float(high)
            candidates = [
                low_f,
                math.nextafter(low_f, high_f),
                0.0,
                math.nextafter(high_f, low_f),
                high_f,
            ]
            return list(
                dict.fromkeys(
                    value
                    for value in candidates
                    if math.isfinite(value) and low_f <= value <= high_f
                )
            )

        if kind == "boolean":
            return [False, True]

        if kind == "enum":
            if len(domain.choices) == 1:
                return [copy.deepcopy(domain.choices[0])]
            return [
                copy.deepcopy(domain.choices[0]),
                copy.deepcopy(domain.choices[-1]),
            ]

        if kind == "string":
            char = domain.alphabet[0] if domain.alphabet else "a"
            sizes = {
                domain.min_size,
                domain.max_size,
                min(domain.min_size + 1, domain.max_size),
            }
            return [char * size for size in sorted(sizes)]

        if kind == "list":
            assert domain.items is not None
            item_values = self.values(domain.items)
            if not item_values:
                return [[]] if domain.min_size == 0 else []
            sizes = {
                domain.min_size,
                domain.max_size,
                min(domain.min_size + 1, domain.max_size),
            }
            return [
                [copy.deepcopy(item_values[0]) for _ in range(size)]
                for size in sorted(sizes)
            ]

        if kind == "object":
            result: dict[str, Any] = {}
            for name, field in domain.fields.items():
                field_values = self.values(field)
                if not field_values:
                    return []
                result[name] = copy.deepcopy(field_values[0])
            return [result]

        return []

    def generate(
        self,
        domains: dict[str, InputDomain],
        baseline: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Vary one parameter at a time around baseline to avoid combinatorial explosion."""
        cases: list[dict[str, Any]] = []
        for name, domain in domains.items():
            for value in self.values(domain):
                arguments = copy.deepcopy(baseline)
                arguments[name] = value
                cases.append(arguments)
        return cases
