"""Module 6 engine: differential testing + adaptive adversarial rounds + minimization."""

import hashlib
import json
from typing import Any

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.adversarial.corroborator import EvidenceBuilder, OracleCorroborator
from backend.adversarial.differential import DifferentialTester
from backend.adversarial.metrics import calculate_metrics, distinct_behaviours
from backend.adversarial.minimizer import CounterexampleMinimizer
from backend.adversarial.mutator import InputMutator
from backend.adversarial.targeted_generator import TargetedGenerator
from backend.execution.orchestrator import REFERENCE_ID
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.schemas.adversarial import (
    AdaptiveRunResult,
    AdversarialReport,
    ComparisonPolicy,
    FailureEvidence,
    TestEvidence,
)
from backend.schemas.execution import ExecutionReport, TestExecutionRecord
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.testing.validator import TestValidator


_CONFIDENCE_ORDER = {"confirmed": 0, "suspected": 1, "inconclusive": 2}
# Minimizing these costs a full timeout per attempt.
_NOT_MINIMIZED = ("timeout", "resource_limit")

LIMITATIONS = [
    "The dynamic reference is LLM-generated; disagreements with it are 'suspected', not proven.",
    "Inputs are only treated as verified when Module 4 marked them valid or they match a user example.",
    "Adaptive inputs are domain-checked but not semantically verified, so their failures are 'inconclusive'.",
    "Adaptive rounds compare function outputs; behavioural properties run only in the baseline.",
    "Counterexample minimization is bounded and greedy, not globally minimal.",
]


def _spec_hash(specification: SoftwareSpecification) -> str:
    return hashlib.sha256(specification.model_dump_json().encode("utf-8")).hexdigest()


def _key(inputs: dict[str, Any]) -> str:
    return json.dumps(inputs, sort_keys=True, default=repr)


class AdaptiveTestingEngine:
    """Feeds observed disagreements back into test generation and shrinks failures."""

    def __init__(
        self,
        sandbox: DockerSandbox | None = None,
        generator: TargetedGenerator | None = None,
        mutator: InputMutator | None = None,
        minimizer: CounterexampleMinimizer | None = None,
        policy: ComparisonPolicy | None = None,
        validator: TestValidator | None = None,
        use_llm: bool = True,
        seed: int = 42,
    ):
        self.sandbox = sandbox or DockerSandbox()
        self.runner = FunctionRunner(self.sandbox)
        self.property_runner = PropertyRunner(self.sandbox)
        self._generator = generator
        self.use_llm = use_llm
        self.mutator = mutator or InputMutator(seed)
        self.minimizer = minimizer or CounterexampleMinimizer()
        self.validator = validator or TestValidator()
        self.policy = policy
        self.differential = DifferentialTester(
            OutputComparator(policy), OracleCorroborator()
        )

    @property
    def generator(self) -> TargetedGenerator:
        if self._generator is None:
            self._generator = TargetedGenerator()
        return self._generator

    def _set_policy(self, policy: ComparisonPolicy) -> None:
        self.policy = policy
        self.differential.comparator = OutputComparator(policy)

    # -------------------------------------------------------------- execution

    def execute_input(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        inputs: dict[str, Any],
        test_id: str,
        input_validity: str = "uncertain",
    ) -> TestExecutionRecord:
        entry_point = specification.entry_point
        return TestExecutionRecord(
            test_id=test_id,
            inputs=inputs,
            input_validity=input_validity,
            reference=self.runner.run(oracle.reference.source_code, entry_point, inputs),
            candidates={
                candidate_id: self.runner.run(code, entry_point, inputs)
                for candidate_id, code in candidates.items()
            },
        )

    # ------------------------------------------------------------ prioritizing

    @staticmethod
    def priority(record: TestExecutionRecord, failures: list[FailureEvidence]) -> int:
        """P(x) = 5F + 3D + 2R + N (design heuristic, not a validated optimum)."""
        related = [f for f in failures if f.test_id == record.test_id]
        confirmed = sum(f.confidence == "confirmed" for f in related)
        suspected = sum(f.confidence == "suspected" for f in related)
        disagreement = max(0, distinct_behaviours(record) - 1)
        runtimes = [
            r.runtime_ms
            for r in record.candidates.values()
            if r.status == "success" and r.runtime_ms is not None and r.runtime_ms >= 1
        ]
        divergence = int(len(runtimes) >= 2 and max(runtimes) / min(runtimes) >= 3)
        inconclusive = sum(f.confidence == "inconclusive" for f in related)
        # Inconclusive differences still mark interesting regions to explore.
        return 5 * confirmed + 3 * disagreement + 2 * divergence + suspected + (inconclusive > 0)

    def _mutation_inputs(
        self,
        records: list[TestExecutionRecord],
        failures: list[FailureEvidence],
        test_suite: TestSuite,
        seen: set[str],
        quota: int,
    ) -> list[dict[str, Any]]:
        if quota <= 0:
            return []
        domains = test_suite.input_domains
        scored = [
            (self.priority(record, failures), index, record)
            for index, record in enumerate(records)
            if self.validator.validate_inputs(record.inputs, domains)
        ]
        if not scored:
            return []
        scored.sort(key=lambda item: (-item[0], item[1]))
        interesting = [item for item in scored if item[0] > 0][:5]
        # Without any interesting seeds, explore from a spread of valid inputs.
        seeds = interesting or scored[:5]
        weights = [max(score, 1) for score, _, _ in seeds]

        produced: list[dict[str, Any]] = []
        attempts = 0
        while len(produced) < quota and attempts < quota * 20:
            attempts += 1
            _, _, seed = self.mutator.rng.choices(seeds, weights=weights)[0]
            mutated = self.mutator.mutate_inputs(seed.inputs)
            key = _key(mutated)
            if key in seen or not self.validator.validate_inputs(mutated, domains):
                continue
            seen.add(key)
            produced.append(mutated)
        return produced

    # --------------------------------------------------------------- the loop

    def _check_inputs(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        test_suite: TestSuite,
        baseline_report: ExecutionReport,
    ) -> None:
        spec_hash = _spec_hash(specification)
        for name, artifact_hash in (
            ("Oracle", oracle.specification_hash),
            ("Test suite", test_suite.specification_hash),
            ("Execution report", baseline_report.specification_hash),
        ):
            if artifact_hash != spec_hash:
                raise ValueError(f"{name} specification mismatch")
        if oracle.status != "reviewed":
            raise ValueError("Oracle has not passed review")
        if not candidates:
            raise ValueError("No candidate implementations")
        if set(candidates) != set(baseline_report.candidate_ids):
            raise ValueError(
                "Candidates must match the execution report: "
                f"{sorted(baseline_report.candidate_ids)}"
            )

    def run(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        test_suite: TestSuite,
        baseline_report: ExecutionReport,
        evidence_by_test: dict[str, TestEvidence] | None = None,
        rounds: int = 2,
        tests_per_round: int = 10,
        no_mutation_required: bool = False,
    ) -> AdaptiveRunResult:
        self._check_inputs(specification, candidates, oracle, test_suite, baseline_report)
        if self.policy is None:
            self._set_policy(suggest_policy(specification))

        self.evidence_builder = EvidenceBuilder(
            specification, oracle, test_suite, no_mutation_required, evidence_by_test
        )
        evidence: dict[str, TestEvidence] = {}

        def evidence_for(record: TestExecutionRecord) -> TestEvidence:
            evidence[record.test_id] = self.evidence_builder.for_input(
                record.test_id, record.inputs, record.input_validity
            )
            return evidence[record.test_id]

        records = list(baseline_report.records)
        failures: list[FailureEvidence] = []
        verified_pairs: set[tuple[str, str]] = set()

        def absorb(record: TestExecutionRecord) -> None:
            record_evidence = evidence_for(record)
            failures.extend(self.differential.compare_record(record, record_evidence))
            for candidate_id in record.candidates:
                if self.differential.is_verified_pair(record, candidate_id, record_evidence):
                    verified_pairs.add((candidate_id, record.test_id))

        for record in records:
            absorb(record)

        # Pydantic copies lists on construction: attach the live lists at the end.
        result = AdaptiveRunResult(records=[], failures=[])
        seen = {_key(record.inputs) for record in records}
        domains = test_suite.input_domains

        for round_index in range(1, rounds + 1):
            print(f"[Round {round_index}/{rounds}] Generating adversarial inputs...", flush=True)
            new_inputs: list[tuple[dict[str, Any], str]] = []

            if self.use_llm and tests_per_round > 0:
                llm_quota = max(1, tests_per_round // 2)
                try:
                    proposals = self.generator.generate(
                        specification,
                        candidates,
                        test_suite,
                        [f for f in failures if f.candidate_id != REFERENCE_ID],
                        tested_inputs=[record.inputs for record in records],
                        reference_code=oracle.reference.source_code,
                        count=llm_quota,
                    )
                    result.llm_calls += 1
                    result.inputs_rejected += getattr(self.generator, "last_rejected", 0)
                    for proposal in proposals:
                        key = _key(proposal.inputs)
                        if key in seen:
                            result.inputs_rejected += 1
                            continue
                        seen.add(key)
                        in_domain = self.validator.validate_inputs(proposal.inputs, domains)
                        new_inputs.append(
                            (proposal.inputs, "uncertain" if in_domain else "out_of_domain")
                        )
                        result.llm_inputs_accepted += 1
                except Exception as error:  # noqa: BLE001 - keep testing without the LLM
                    result.llm_calls += 1
                    result.warnings.append(
                        f"Round {round_index}: LLM generation failed ({type(error).__name__}: "
                        f"{str(error)[:200]}); continuing with mutations only"
                    )

            mutations = self._mutation_inputs(
                records, failures, test_suite, seen, tests_per_round - len(new_inputs)
            )
            result.mutation_inputs_accepted += len(mutations)
            new_inputs.extend((inputs, "uncertain") for inputs in mutations)

            if not new_inputs:
                result.warnings.append(f"Round {round_index}: no new inputs could be generated")
                break

            for index, (inputs, validity) in enumerate(new_inputs, start=1):
                test_id = f"ADV_R{round_index}_{index:03d}"
                print(f"  [{index}/{len(new_inputs)}] Executing {test_id}", flush=True)
                record = self.execute_input(
                    specification, candidates, oracle, inputs, test_id, validity
                )
                records.append(record)
                result.adaptive_test_ids.append(test_id)
                absorb(record)

            result.rounds_completed = round_index

        result.records = records
        result.failures = failures
        result.verified_pairs = sorted(verified_pairs)
        self._records_by_id = {record.test_id: record for record in records}
        return result

    # ----------------------------------------------------------- minimization

    def minimize_failure(
        self,
        failure: FailureEvidence,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        test_suite: TestSuite,
        max_attempts: int = 15,
    ) -> FailureEvidence:
        """Reproduce a failure, then shrink its input while the SAME failure persists.

        Must be called after run(). Updates and returns the failure.
        """
        candidate_id = failure.candidate_id
        code = candidates[candidate_id]
        domains = test_suite.input_domains
        original_record = self._records_by_id.get(failure.test_id)
        original_validity = original_record.input_validity if original_record else "uncertain"
        original_in_domain = self.validator.validate_inputs(failure.original_input, domains)
        prop = next(
            (p for p in oracle.properties if p.property_id == failure.property_id), None
        )
        cache: dict[str, bool] = {}

        def reproduces(inputs: dict[str, Any], test_id: str, validity: str) -> bool:
            key = _key(inputs)
            if key in cache:
                return cache[key]
            if self.validator.validate_inputs(inputs, domains) != original_in_domain:
                cache[key] = False
                return False
            record = self.execute_input(
                specification, {candidate_id: code}, oracle, inputs, test_id, validity
            )
            if failure.failure_type == "property_violation" and prop is not None:
                entry = specification.entry_point
                record.properties = {
                    REFERENCE_ID: [self.property_runner.run(
                        oracle.reference.source_code, entry, inputs, prop)],
                    candidate_id: [self.property_runner.run(code, entry, inputs, prop)],
                }
            observed = self.differential.compare_record(
                record, self.evidence_builder.for_input(test_id, inputs, validity)
            )
            cache[key] = any(
                f.candidate_id == candidate_id
                and f.failure_type == failure.failure_type
                and f.property_id == failure.property_id
                for f in observed
            )
            return cache[key]

        failure.reproduced = reproduces(
            failure.original_input, failure.test_id, original_validity
        )
        failure.original_complexity = self.minimizer.input_complexity(failure.original_input)
        if not failure.reproduced:
            failure.explanation += " (did not reproduce on re-execution)"
            return failure

        minimized, attempts = self.minimizer.minimize(
            failure.original_input,
            lambda inputs: reproduces(inputs, "MINIMIZED", "uncertain"),
            max_attempts=max_attempts,
        )
        failure.minimization_attempts = attempts
        if _key(minimized) != _key(failure.original_input):
            failure.minimized_input = minimized
            failure.minimized_complexity = self.minimizer.input_complexity(minimized)
            # A reduced input is only confirmed if its own expectation is verified.
            minimized_evidence = self.evidence_builder.for_input(
                "MINIMIZED", minimized, "uncertain"
            )
            failure.minimized_confidence = self.differential.corroborator.classify(
                failure.failure_type,
                minimized_evidence,
                failure.property_id,
                against_verified_expected=minimized_evidence.expected_output_verified,
            )
        return failure

    def select_for_minimization(
        self, failures: list[FailureEvidence], limit: int
    ) -> list[FailureEvidence]:
        """Strongest evidence first, covering distinct (candidate, failure type) pairs
        before repeating a pair for another property."""
        eligible = sorted(
            (
                f for f in failures
                if f.candidate_id != REFERENCE_ID and f.failure_type not in _NOT_MINIMIZED
            ),
            key=lambda f: _CONFIDENCE_ORDER[f.confidence],
        )
        chosen: list[FailureEvidence] = []
        seen_kinds: set[tuple] = set()
        seen_groups: set[tuple] = set()
        for distinct_kinds_only in (True, False):
            for failure in eligible:
                if len(chosen) >= limit:
                    return chosen
                kind = (failure.candidate_id, failure.failure_type)
                group = (*kind, failure.property_id)
                if group in seen_groups or (distinct_kinds_only and kind in seen_kinds):
                    continue
                seen_kinds.add(kind)
                seen_groups.add(group)
                chosen.append(failure)
        return chosen

    # -------------------------------------------------------------- top level

    def evaluate(
        self,
        specification: SoftwareSpecification,
        candidates: dict[str, str],
        oracle: OracleBundle,
        test_suite: TestSuite,
        baseline_report: ExecutionReport,
        evidence_by_test: dict[str, TestEvidence] | None = None,
        rounds: int = 2,
        tests_per_round: int = 10,
        max_minimizations: int = 3,
        minimization_attempts: int = 15,
        no_mutation_required: bool = False,
    ) -> AdversarialReport:
        run = self.run(
            specification, candidates, oracle, test_suite, baseline_report,
            evidence_by_test, rounds, tests_per_round, no_mutation_required,
        )

        selected = self.select_for_minimization(run.failures, max_minimizations)
        for index, failure in enumerate(selected, start=1):
            print(
                f"[Minimize {index}/{len(selected)}] {failure.candidate_id} "
                f"{failure.failure_type} on {failure.test_id}",
                flush=True,
            )
            self.minimize_failure(
                failure, specification, candidates, oracle, test_suite,
                max_attempts=minimization_attempts,
            )

        metrics = calculate_metrics(
            run.records, run.failures, run.verified_pairs, run.adaptive_test_ids
        )
        generation_model = None
        if self.use_llm and self._generator is not None:
            generation_model = self._generator.last_model_used or self._generator.model

        return AdversarialReport(
            specification_hash=_spec_hash(specification),
            candidate_ids=list(candidates),
            comparison_policy=self.policy,
            generation_model=generation_model,
            rounds_requested=rounds,
            tests_per_round=tests_per_round,
            run=run,
            metrics=metrics,
            limitations=LIMITATIONS,
        )
