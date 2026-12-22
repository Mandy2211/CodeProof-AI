"""Deterministic, type-driven input mutation (no knowledge of the problem domain)."""

import copy
import random
from typing import Any


class InputMutator:
    """Produces variations of interesting inputs by mutating JSON values by type."""

    def __init__(self, seed: int = 42):
        self.rng = random.Random(seed)

    def mutate_value(self, value: Any, depth: int = 0) -> Any:
        if type(value) is bool:
            return not value

        if type(value) is int:
            return self.rng.choice(
                [0, 1, -1, value + 1, value - 1, -value, value * 2, value // 2]
            )

        if type(value) is float:
            return self.rng.choice(
                [0.0, -value, value / 2, value * 2, value + 0.1, round(value), 1e-9]
            )

        if isinstance(value, str):
            return self.rng.choice(
                [
                    "",
                    value.upper(),
                    value.lower(),
                    value[::-1],
                    value + " ",
                    " " + value,
                    value[: len(value) // 2],
                    value + value,
                ]
            )

        if isinstance(value, list):
            if not value:
                return value
            result = copy.deepcopy(value)
            operation = self.rng.choice(
                ["reverse", "delete", "duplicate", "replace", "empty", "sort", "swap"]
            )
            index = self.rng.randrange(len(result))
            if operation == "reverse":
                return result[::-1]
            if operation == "empty":
                return []
            if operation == "sort":
                try:
                    return sorted(result)
                except TypeError:
                    return result[::-1]
            if operation == "delete":
                result.pop(index)
            elif operation == "duplicate":
                result.insert(self.rng.randrange(len(result) + 1), copy.deepcopy(result[index]))
            elif operation == "swap" and len(result) > 1:
                other = self.rng.randrange(len(result))
                result[index], result[other] = result[other], result[index]
            elif depth < 3:
                result[index] = self.mutate_value(result[index], depth + 1)
            return result

        if isinstance(value, dict):
            if not value or depth >= 3:
                return value
            result = copy.deepcopy(value)
            key = self.rng.choice(sorted(result))
            result[key] = self.mutate_value(result[key], depth + 1)
            return result

        return value

    def mutate_inputs(self, inputs: dict[str, Any]) -> dict[str, Any]:
        """Mutate one (occasionally two) parameters of an input dict."""
        if not inputs:
            return dict(inputs)
        mutated = copy.deepcopy(inputs)
        names = sorted(mutated)
        count = 2 if len(names) > 1 and self.rng.random() < 0.25 else 1
        for name in self.rng.sample(names, count):
            mutated[name] = self.mutate_value(mutated[name])
        return mutated
