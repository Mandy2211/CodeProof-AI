"""Deterministic input domain validation and test case deduplication (Module 4)."""

import json
import math
from typing import Any

from backend.schemas.test_suite import GeneratedTestCase, InputDomain


def _canonical_key(case: GeneratedTestCase) -> str:
    payload = {
        "inputs": case.inputs,
        "properties": sorted(case.target_properties),
        "expected_output": case.expected_output,
        "expected_known": case.expected_output_known,
        "source": case.expectation_source,
    }
    try:
        return json.dumps(payload, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError):
        return json.dumps(payload, sort_keys=True, default=repr, allow_nan=True)


class TestValidator:
    """Validates candidate test inputs against InputDomain specs and removes duplicates."""

    def matches_domain(self, value: Any, domain: InputDomain) -> bool:
        kind = domain.data_type

        if kind == "integer":
            if type(value) is not int:
                return False
            if domain.min_value is not None and value < domain.min_value:
                return False
            if domain.max_value is not None and value > domain.max_value:
                return False
            return True

        if kind == "float":
            if type(value) not in (int, float):
                return False
            if not math.isfinite(value):
                return False
            if domain.min_value is not None and value < domain.min_value:
                return False
            if domain.max_value is not None and value > domain.max_value:
                return False
            return True

        if kind == "boolean":
            return type(value) is bool

        if kind == "enum":
            return any(
                type(value) is type(choice) and value == choice
                for choice in domain.choices
            )

        if kind == "string":
            if not isinstance(value, str):
                return False
            if not (domain.min_size <= len(value) <= domain.max_size):
                return False
            if domain.alphabet is not None:
                return all(char in domain.alphabet for char in value)
            return True

        if kind == "list":
            if not isinstance(value, list):
                return False
            if not (domain.min_size <= len(value) <= domain.max_size):
                return False
            assert domain.items is not None
            return all(self.matches_domain(item, domain.items) for item in value)

        if kind == "object":
            if not isinstance(value, dict):
                return False
            if set(value) != set(domain.fields):
                return False
            return all(
                self.matches_domain(value[name], field)
                for name, field in domain.fields.items()
            )

        return False

    def validate_inputs(
        self,
        inputs: dict[str, Any],
        domains: dict[str, InputDomain],
    ) -> bool:
        if set(inputs) != set(domains):
            return False
        return all(
            self.matches_domain(inputs[name], domain)
            for name, domain in domains.items()
        )

    def deduplicate(
        self,
        test_cases: list[GeneratedTestCase],
    ) -> list[GeneratedTestCase]:
        seen: set[str] = set()
        unique: list[GeneratedTestCase] = []
        for case in test_cases:
            key = _canonical_key(case)
            if key not in seen:
                seen.add(key)
                unique.append(case)
        return unique
