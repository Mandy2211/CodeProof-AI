"""Builds scaled workloads from Module 4 input domains and seed inputs.

Supports list-length, string-length and integer-value dimensions. Anything else (or a
relationally constrained input it cannot construct) is reported as unsupported
instead of fabricating inputs.
"""

import copy
import random
import string
from typing import Any

from backend.schemas.performance import PerformanceWorkload, WorkloadDimension
from backend.schemas.test_suite import InputDomain, TestSuite
from backend.testing.validator import TestValidator


COLLECTION_SIZES = [100, 300, 1000, 3000, 10000]
INTEGER_SIZES = [10, 30, 100, 300, 1000]
_PRIORITY = {"list": 0, "string": 1, "integer": 2}


class UnsupportedWorkload(ValueError):
    """No scalable dimension can be constructed safely for this specification."""


class DynamicInputScaler:
    def __init__(self, validator: TestValidator | None = None, seed: int = 42):
        self.validator = validator or TestValidator()
        self.seed = seed

    # ------------------------------------------------------------ dimension

    def select_dimension(
        self,
        test_suite: TestSuite,
        parameter: str | None = None,
        sizes: list[int] | None = None,
    ) -> WorkloadDimension:
        domains = test_suite.input_domains
        if parameter is not None:
            if parameter not in domains:
                raise UnsupportedWorkload(f"Unknown parameter '{parameter}'")
            names = [parameter]
        else:
            names = sorted(
                (n for n, d in domains.items() if d.data_type in _PRIORITY),
                key=lambda n: (_PRIORITY[domains[n].data_type], n),
            )
        if not names or domains[names[0]].data_type not in _PRIORITY:
            raise UnsupportedWorkload(
                "No list, string or integer parameter to scale "
                f"(parameter types: {sorted({d.data_type for d in domains.values()})})"
            )

        name = names[0]
        domain = domains[name]
        if domain.data_type == "integer":
            low = max(1, int(domain.min_value) if domain.min_value is not None else 1)
            high = int(domain.max_value) if domain.max_value is not None else max(INTEGER_SIZES)
            chosen = sorted({s for s in (sizes or INTEGER_SIZES) if low <= s <= high})
            if len(chosen) < 2:
                raise UnsupportedWorkload(
                    f"Integer parameter '{name}' range [{low}, {high}] is too narrow to scale"
                )
            return WorkloadDimension(
                parameter_path=[name], scaling_type="integer_value", size_metric=f"value_of_{name}",
                min_size=chosen[0], max_size=chosen[-1], suggested_sizes=chosen,
            )

        chosen = sorted({s for s in (sizes or COLLECTION_SIZES) if s >= max(1, domain.min_size)})
        scaling = "list_length" if domain.data_type == "list" else "string_length"
        return WorkloadDimension(
            parameter_path=[name], scaling_type=scaling,
            size_metric=f"{'length' if scaling == 'string_length' else 'items'}_of_{name}",
            min_size=chosen[0], max_size=chosen[-1], suggested_sizes=chosen,
        )

    # ------------------------------------------------------------ generators

    def _distinct_items(self, domain: InputDomain, size: int, rng: random.Random) -> list | None:
        """n distinct values from an item domain, or None if the domain is too small."""
        if domain.data_type == "integer":
            low = int(domain.min_value) if domain.min_value is not None else 0
            high = int(domain.max_value) if domain.max_value is not None else low + 10 * size
            if high - low + 1 < size:
                return None
            return rng.sample(range(low, high + 1), size)
        if domain.data_type == "float":
            low = domain.min_value if domain.min_value is not None else 0.0
            high = domain.max_value if domain.max_value is not None else low + size
            step = (high - low) / (size + 1)
            if step <= 0:
                return None
            values = [low + step * (i + 1) for i in range(size)]
            rng.shuffle(values)
            return values
        if domain.data_type == "string":
            alphabet = domain.alphabet or string.ascii_lowercase
            base = len(set(alphabet))
            alphabet = "".join(sorted(set(alphabet)))
            length = max(1, domain.min_size)
            while base ** length < size:
                length += 1
            if length > domain.max_size:
                return None
            values = []
            for index in range(size):
                chars, number = [], index
                for _ in range(length):
                    number, digit = divmod(number, base)
                    chars.append(alphabet[digit])
                values.append("".join(chars))
            rng.shuffle(values)
            return values
        return None

    def _family_values(
        self, dimension: WorkloadDimension, domain: InputDomain, seed_value: Any, size: int,
        rng: random.Random,
    ) -> dict[str, Any]:
        """{family: value} for one size; families that cannot be built are omitted."""
        if dimension.scaling_type == "integer_value":
            return {"value": size}

        if dimension.scaling_type == "string_length":
            alphabet = domain.alphabet or (seed_value if seed_value else string.ascii_lowercase)
            families = {"random": "".join(rng.choice(alphabet) for _ in range(size))}
            if seed_value:
                families["repeated"] = (seed_value * (size // len(seed_value) + 1))[:size]
            return families

        families: dict[str, Any] = {}
        if isinstance(seed_value, list) and seed_value:
            families["resampled"] = [copy.deepcopy(rng.choice(seed_value)) for _ in range(size)]
        distinct = self._distinct_items(domain.items, size, rng) if domain.items else None
        if distinct is not None:
            families["distinct"] = distinct
            try:
                families["sorted"] = sorted(distinct)
            except TypeError:
                pass
        return families

    def generate(
        self,
        test_suite: TestSuite,
        dimension: WorkloadDimension,
        families: list[str] | None = None,
    ) -> tuple[list[PerformanceWorkload], list[str]]:
        """Workloads (identical for every implementation) and warnings."""
        name = dimension.parameter_path[0]
        domains = test_suite.input_domains
        domain = domains[name]

        valid_seeds = [
            case for case in test_suite.test_cases
            if self.validator.validate_inputs(case.inputs, domains)
        ]
        valid_seeds.sort(key=lambda case: case.input_validity != "valid")
        if not valid_seeds:
            raise UnsupportedWorkload("No domain-valid seed input in the test suite")
        seed_case = next(
            (c for c in valid_seeds if c.inputs.get(name) not in (None, [], "")),
            valid_seeds[0],
        )
        base_inputs = seed_case.inputs

        warnings: list[str] = []
        workloads: list[PerformanceWorkload] = []
        for size in dimension.suggested_sizes:
            rng = random.Random(f"{self.seed}:{size}")
            values = self._family_values(dimension, domain, base_inputs.get(name), size, rng)
            for family, value in values.items():
                if families and family not in families:
                    continue
                inputs = {**copy.deepcopy(base_inputs), name: value}
                # Only the scaled size may exceed the (test-oriented) domain size bound.
                relaxed = dict(domains)
                if dimension.scaling_type in ("list_length", "string_length"):
                    relaxed[name] = domain.model_copy(update={"max_size": max(domain.max_size, size)})
                if not self.validator.validate_inputs(inputs, relaxed):
                    warnings.append(f"{family} n={size}: generated input violates the input domain")
                    continue
                workloads.append(PerformanceWorkload(
                    workload_id=f"{family}_n{size}", family=family, input_size=size, inputs=inputs,
                ))

        if not workloads:
            raise UnsupportedWorkload("No valid workload could be generated: " + "; ".join(warnings))
        if dimension.scaling_type in ("list_length", "string_length") and dimension.max_size > domain.max_size:
            warnings.append(
                f"Sizes exceed the test domain's max_size ({domain.max_size}) for '{name}'; "
                "confirm the specification allows large inputs"
            )
        return workloads, warnings
