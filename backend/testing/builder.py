"""Dynamic test suite builder combining LLM planning, Hypothesis, and boundary testing."""

import hashlib
from typing import Any

import hypothesis

from backend.config import get_random_test_count, get_test_seed
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import GeneratedTestCase, TestSuite
from backend.testing.boundary import BoundaryGenerator
from backend.testing.planner import TestPlanner
from backend.testing.strategies import RandomInputGenerator
from backend.testing.validator import TestValidator


class TestSuiteBuilder:
    """Orchestrates Module 4 dynamic test suite construction from a spec and reviewed oracle."""

    def __init__(
        self,
        planner: TestPlanner | None = None,
        random_generator: RandomInputGenerator | None = None,
        boundary_generator: BoundaryGenerator | None = None,
        validator: TestValidator | None = None,
    ):
        self.planner = planner or TestPlanner()
        self.random_generator = random_generator or RandomInputGenerator()
        self.boundary_generator = boundary_generator or BoundaryGenerator()
        self.validator = validator or TestValidator()

    def build(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        random_count: int | None = None,
        seed: int | None = None,
    ) -> TestSuite:
        resolved_count = (
            get_random_test_count() if random_count is None else random_count
        )
        resolved_seed = get_test_seed() if seed is None else seed

        spec_hash = hashlib.sha256(
            specification.model_dump_json().encode("utf-8")
        ).hexdigest()

        if oracle.specification_hash != spec_hash:
            raise ValueError("Oracle and specification mismatch")

        if oracle.status != "reviewed":
            raise ValueError("Oracle requires review before use")

        if specification.unresolved_requirements:
            raise ValueError("Resolve specification ambiguities")

        print("[1/5] Generating test plan...", flush=True)
        plan = self.planner.generate(specification, oracle)
        domains = plan.input_domains
        expected_parameters = {parameter.name for parameter in specification.parameters}

        if set(domains) != expected_parameters:
            raise ValueError(
                "Generated input domains do not match function parameters"
            )

        warnings: list[str] = []
        test_cases: list[GeneratedTestCase] = []

        print("[2/5] Processing targeted tests...", flush=True)
        for case in plan.targeted_tests:
            if set(case.inputs) != expected_parameters:
                warnings.append(f"{case.test_id}: parameter mismatch")
                continue

            matches = self.validator.validate_inputs(case.inputs, domains)
            if case.category == "invalid":
                # Intended invalidity is not yet proven.
                case.input_validity = "uncertain"
            elif not matches:
                case.input_validity = "uncertain"
                warnings.append(f"{case.test_id}: outside generated domain")
            elif plan.cross_parameter_constraints:
                case.input_validity = "uncertain"

            test_cases.append(case)

        print("[3/5] Generating randomized inputs...", flush=True)
        random_inputs = self.random_generator.generate(
            domains,
            count=resolved_count,
            seed=resolved_seed,
        )
        # The generated domain is provisional.
        validity = "uncertain"
        for arguments in random_inputs:
            if not self.validator.validate_inputs(arguments, domains):
                continue
            test_cases.append(
                GeneratedTestCase(
                    test_id="TEMP",
                    inputs=arguments,
                    category="random",
                    description="Hypothesis-generated input",
                    generation_source="hypothesis",
                    input_validity=validity,
                )
            )

        print("[4/5] Generating boundary inputs...", flush=True)
        baseline: dict[str, Any] | None = None
        if random_inputs:
            baseline = random_inputs[0]
        else:
            synth_baseline: dict[str, Any] = {}
            for name, domain in domains.items():
                vals = self.boundary_generator.values(domain)
                if not vals:
                    synth_baseline = {}
                    break
                synth_baseline[name] = vals[0]
            if set(synth_baseline) == expected_parameters:
                baseline = synth_baseline

        if baseline is not None:
            boundary_inputs = self.boundary_generator.generate(domains, baseline)
            for arguments in boundary_inputs:
                if not self.validator.validate_inputs(arguments, domains):
                    continue
                test_cases.append(
                    GeneratedTestCase(
                        test_id="TEMP",
                        inputs=arguments,
                        category="boundary",
                        description="Deterministic boundary test",
                        generation_source="boundary_engine",
                        input_validity=validity,
                    )
                )

        print("[5/5] Deduplicating tests...", flush=True)
        test_cases = self.validator.deduplicate(test_cases)
        for index, case in enumerate(test_cases, start=1):
            case.test_id = f"TC_{index:04d}"

        if plan.cross_parameter_constraints:
            warnings.append(
                "Cross-parameter constraints require independent validation before scoring"
            )

        gen_model = (
            getattr(self.planner, "last_model_used", None) or self.planner.model
        )

        return TestSuite(
            specification_hash=spec_hash,
            generation_model=gen_model,
            seed=resolved_seed,
            hypothesis_version=hypothesis.__version__,
            input_domains=domains,
            test_cases=test_cases,
            potential_failure_modes=plan.potential_failure_modes,
            cross_parameter_constraints=plan.cross_parameter_constraints,
            limitations=plan.limitations,
            validation_warnings=warnings,
        )
