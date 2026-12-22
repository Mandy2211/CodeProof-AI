"""Dynamic Hypothesis strategy builder and reproducible input sampler (Module 4)."""

from typing import Any

from hypothesis import (
    HealthCheck,
    Phase,
    given,
    seed as hypothesis_seed,
    settings,
    strategies as st,
)

from backend.schemas.test_suite import InputDomain


class StrategyBuilder:
    """Converts recursive InputDomain JSON descriptions into Hypothesis strategies."""

    def build(self, domain: InputDomain) -> st.SearchStrategy[Any]:
        data_type = domain.data_type

        if data_type == "integer":
            return st.integers(
                min_value=(
                    int(domain.min_value) if domain.min_value is not None else -1000
                ),
                max_value=(
                    int(domain.max_value) if domain.max_value is not None else 1000
                ),
            )

        if data_type == "float":
            return st.floats(
                min_value=(
                    domain.min_value if domain.min_value is not None else -1000.0
                ),
                max_value=(
                    domain.max_value if domain.max_value is not None else 1000.0
                ),
                allow_nan=False,
                allow_infinity=False,
            )

        if data_type == "boolean":
            return st.booleans()

        if data_type == "string":
            alphabet = (
                domain.alphabet
                if domain.alphabet is not None
                else st.characters(exclude_categories=("Cs",))
            )
            return st.text(
                alphabet=alphabet,
                min_size=domain.min_size,
                max_size=domain.max_size,
            )

        if data_type == "enum":
            return st.sampled_from(domain.choices)

        if data_type == "list":
            assert domain.items is not None
            return st.lists(
                self.build(domain.items),
                min_size=domain.min_size,
                max_size=domain.max_size,
            )

        if data_type == "object":
            return st.fixed_dictionaries(
                {name: self.build(field) for name, field in domain.fields.items()}
            )

        raise ValueError(f"Unsupported domain: {data_type}")

    def build_arguments(
        self, domains: dict[str, InputDomain]
    ) -> st.SearchStrategy[dict[str, Any]]:
        return st.fixed_dictionaries(
            {name: self.build(domain) for name, domain in domains.items()}
        )


class RandomInputGenerator:
    """Reproducibly samples structured inputs from Hypothesis strategies."""

    def __init__(self):
        self.builder = StrategyBuilder()

    def generate(
        self,
        domains: dict[str, InputDomain],
        count: int = 100,
        seed: int = 42,
    ) -> list[dict[str, Any]]:
        if count < 1:
            return []

        generated: list[dict[str, Any]] = []
        strategy = self.builder.build_arguments(domains)

        @hypothesis_seed(seed)
        @settings(
            max_examples=count,
            database=None,
            deadline=None,
            phases=(Phase.generate,),
            suppress_health_check=list(HealthCheck),
        )
        @given(arguments=strategy)
        def collect(arguments: dict[str, Any]) -> None:
            generated.append(arguments)

        collect()
        return generated
