"""Bounded greedy counterexample minimization.

Produces a smaller input that still reproduces the same failure within a fixed budget.
It does not guarantee a globally minimal counterexample.
"""

import copy
import json
from typing import Any, Callable, Iterator


MAX_REDUCTIONS_PER_VALUE = 40


class CounterexampleMinimizer:
    """Shrinks JSON inputs while a failure predicate keeps holding."""

    def complexity(self, value: Any) -> float:
        """Consistent size measure used for minimization and reduction metrics."""
        if type(value) is bool or value is None:
            return 1
        if type(value) is int:
            return 1 + len(str(abs(value)))
        if type(value) is float:
            return 1 + len(repr(abs(value)))
        if isinstance(value, str):
            return 1 + len(value)
        if isinstance(value, list):
            return 1 + sum(self.complexity(item) for item in value)
        if isinstance(value, dict):
            return 1 + sum(self.complexity(item) for item in value.values())
        return 1

    def input_complexity(self, inputs: dict[str, Any]) -> float:
        return sum(self.complexity(value) for value in inputs.values())

    def reductions(self, value: Any) -> Iterator[Any]:
        """Yield simpler variants of a value (never the value itself)."""
        if type(value) is bool or value is None:
            if value is True:
                yield False
            return

        if type(value) is int:
            for candidate in (0, 1, value // 2, abs(value) if value < 0 else None):
                if candidate is not None and candidate != value:
                    yield candidate
            return

        if type(value) is float:
            for candidate in (0.0, 1.0, float(round(value)), value / 2):
                if candidate != value:
                    yield candidate
            return

        if isinstance(value, str):
            if value:
                yield ""
                half = len(value) // 2
                if half:
                    yield value[:half]
                    yield value[half:]
                for index in range(min(len(value), 12)):
                    yield value[:index] + value[index + 1:]
            return

        if isinstance(value, list):
            if not value:
                return
            yield []
            half = len(value) // 2
            if half:
                yield value[:half]
                yield value[half:]
            for index in range(min(len(value), 12)):
                yield value[:index] + value[index + 1:]
            for index, item in enumerate(value[:12]):
                for smaller in self.reductions(item):
                    reduced = copy.deepcopy(value)
                    reduced[index] = smaller
                    yield reduced
            return

        if isinstance(value, dict):
            # Object shapes are fixed by the input domain: only shrink field values.
            for key in sorted(value):
                for smaller in self.reductions(value[key]):
                    reduced = copy.deepcopy(value)
                    reduced[key] = smaller
                    yield reduced

    def input_reductions(self, inputs: dict[str, Any]) -> list[dict[str, Any]]:
        """Simpler whole-input variants, simplest first."""
        current = self.input_complexity(inputs)
        variants: list[dict[str, Any]] = []
        for name in sorted(inputs):
            for count, smaller in enumerate(self.reductions(inputs[name])):
                if count >= MAX_REDUCTIONS_PER_VALUE:
                    break
                candidate = {**inputs, name: smaller}
                if self.input_complexity(candidate) < current:
                    variants.append(candidate)
        variants.sort(key=self.input_complexity)
        return variants

    def minimize(
        self,
        inputs: dict[str, Any],
        predicate: Callable[[dict[str, Any]], bool],
        max_attempts: int = 15,
    ) -> tuple[dict[str, Any], int]:
        """Greedy first-improvement shrinking. Returns (smallest input, attempts used)."""
        current = copy.deepcopy(inputs)
        attempts = 0
        tried: set[str] = set()

        improved = True
        while improved and attempts < max_attempts:
            improved = False
            for candidate in self.input_reductions(current):
                key = json.dumps(candidate, sort_keys=True, default=repr)
                if key in tried:
                    continue
                tried.add(key)
                if attempts >= max_attempts:
                    break
                attempts += 1
                if predicate(candidate):
                    current = candidate
                    improved = True
                    break

        return current, attempts
