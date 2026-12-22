"""Tests for Module 6: Differential & Adaptive Adversarial Testing.

Controlled examples here are unit-test fixtures, not evaluation benchmarks.
"""

import hashlib
import importlib.util
from pathlib import Path

import pytest

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.adversarial.corroborator import EvidenceBuilder, OracleCorroborator
from backend.adversarial.differential import DifferentialTester
from backend.adversarial.engine import AdaptiveTestingEngine
from backend.adversarial.metrics import calculate_metrics
from backend.adversarial.minimizer import CounterexampleMinimizer
from backend.adversarial.mutator import InputMutator
from backend.adversarial.prompts import build_adversarial_prompt
from backend.adversarial.targeted_generator import TargetedGenerator
from backend.execution.orchestrator import REFERENCE_ID, ExecutionOrchestrator
from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.schemas.adversarial import ComparisonPolicy, TestEvidence
from backend.schemas.execution import (
    ExecutionConfig,
    ExecutionResult,
    PropertyResult,
    TestExecutionRecord,
)
from backend.schemas.oracle import (
    OracleBundle,
    OracleProperty,
    OracleReview,
    ReferenceImplementation,
)
from backend.schemas.specification import ExampleCase, ParameterSpec, SoftwareSpecification
from backend.schemas.test_suite import GeneratedTestCase, InputDomain, TestSuite


ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("m6_worker", ROOT / "sandbox" / "worker.py")
worker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker)


REFERENCE = "def dedupe(items):\n    return list(dict.fromkeys(items))\n"
LOOP = (
    "def dedupe(items):\n"
    "    result = []\n"
    "    for item in items:\n"
    "        if item not in result:\n"
    "            result.append(item)\n"
    "    return result\n"
)
SORTED_SET = "def dedupe(items):\n    return sorted(set(items))\n"
ORDER_PROPERTY = (
    "def check(candidate, inputs):\n"
    "    out = candidate(**inputs)\n"
    "    firsts = [x for i, x in enumerate(inputs['items']) if x not in inputs['items'][:i]]\n"
    "    return out == firsts\n"
)


class FakeSandbox:
    """Runs the real worker in-process (trusted fixture code only, no Docker)."""

    image = "fake-sandbox"

    def __init__(self):
        self.config = ExecutionConfig()
        self.calls = 0

    def execute(self, request):
        self.calls += 1
        data = request.model_dump()
        data["timeout_seconds"] = None
        return ExecutionResult.model_validate(worker.execute(data))


class FakeLLMClient:
    model = "fake/model"
    last_model_used = "fake/model"

    def __init__(self, response):
        self.response = response
        self.prompts = []

    def generate_json(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        return self.response


def ok(output, mutated=False, runtime=0.01):
    return ExecutionResult(status="success", output=output, input_mutated=mutated, runtime_ms=runtime)


def err(error_type="ValueError"):
    return ExecutionResult(status="runtime_error", error_type=error_type)


def record(reference, candidates, test_id="T1", inputs=None, validity="valid", properties=None):
    return TestExecutionRecord(
        test_id=test_id,
        inputs=inputs or {"items": [3, 1, 3]},
        input_validity=validity,
        reference=reference,
        candidates=candidates,
        properties=properties or {},
    )


VERIFIED_INPUT = TestEvidence(input_verified=True)


def spec_obj(examples=None):
    return SoftwareSpecification(
        title="Dedupe",
        original_requirement="Remove duplicates preserving order",
        description="Remove duplicates while preserving first-occurrence order",
        task_type="data_processing",
        entry_point="dedupe",
        parameters=[ParameterSpec(name="items", data_type="list[int]", description="values")],
        return_type="list[int]",
        return_description="deduplicated list",
        functional_requirements=["Preserve original order"],
        examples=examples or [],
        execution_type="pure_function",
    )


def spec_hash(spec):
    return hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()


def oracle_obj(spec, status="reviewed"):
    return OracleBundle(
        specification_hash=spec_hash(spec),
        reference_model="m", property_model="m", reviewer_model="m",
        reference=ReferenceImplementation(source_code=REFERENCE, explanation="ref"),
        properties=[OracleProperty(
            property_id="P001", description="order", requirement="Preserve order",
            category="functional", assertion_code=ORDER_PROPERTY,
        )],
        review=OracleReview(verdict="acceptable"),
        status=status,
    )


def suite_obj(spec, inputs_list=None):
    inputs_list = inputs_list or [[1, 2, 3], [1, 1, 2], [5, 2, 5, 1]]
    return TestSuite(
        specification_hash=spec_hash(spec),
        generation_model="m",
        seed=42,
        input_domains={"items": InputDomain(
            data_type="list", max_size=12,
            items=InputDomain(data_type="integer", min_value=0, max_value=9),
        )},
        test_cases=[
            GeneratedTestCase(
                test_id=f"TC_{i:04d}", inputs={"items": items}, category="normal",
                description="t", target_properties=["P001"], input_validity="valid",
            )
            for i, items in enumerate(inputs_list, start=1)
        ],
        potential_failure_modes=[],
    )


# ------------------------------------------------------------------ comparator


def test_comparator_modes():
    exact = OutputComparator()
    assert not exact.equal([1, 2], [2, 1])
    assert not exact.equal(True, 1)
    assert not exact.equal(1, 1.0)
    assert exact.equal({"a": 1, "b": 2}, {"b": 2, "a": 1})

    unordered = OutputComparator(ComparisonPolicy(mode="unordered"))
    assert unordered.equal([1, 2], [2, 1])
    assert not unordered.equal([1, 1, 2], [1, 2, 2])

    numeric = OutputComparator(ComparisonPolicy(mode="numeric_tolerance"))
    assert numeric.equal(0.3, 0.1 + 0.2)
    assert numeric.equal([0.3], [0.30000000000000004])
    assert not numeric.equal(0.3, 0.31)


def test_suggest_policy_never_auto_unordered():
    assert suggest_policy(spec_obj()).mode == "exact"
    float_spec = spec_obj().model_copy(update={"return_type": "float"})
    assert suggest_policy(float_spec).mode == "numeric_tolerance"


# ---------------------------------------------------------------- corroborator


def test_corroborator_hierarchy():
    corroborator = OracleCorroborator()
    assert corroborator.classify("output_mismatch", TestEvidence()) == "inconclusive"
    assert corroborator.classify("output_mismatch", VERIFIED_INPUT) == "suspected"
    verified = TestEvidence(input_verified=True, expected_output_verified=True, expected_output=1)
    assert corroborator.classify("output_mismatch", verified, against_verified_expected=True) == "confirmed"
    with_prop = TestEvidence(input_verified=True, verified_property_ids={"P1"})
    assert corroborator.classify("property_violation", with_prop, "P1") == "confirmed"
    assert corroborator.classify("property_violation", with_prop, "P2") == "suspected"


def test_evidence_builder_uses_user_examples_and_validity():
    spec = spec_obj([ExampleCase(
        description="e", inputs={"items": [2, 2]}, expected_output=[2], source="user_provided",
    )])
    builder = EvidenceBuilder(spec, oracle_obj(spec), suite_obj(spec))
    example = builder.for_input("X", {"items": [2, 2]}, "uncertain")
    assert example.input_verified and example.expected_output_verified
    assert example.expected_output == [2]
    assert builder.for_input("Y", {"items": [1]}, "valid").input_verified
    assert not builder.for_input("Z", {"items": [1]}, "uncertain").input_verified


# ---------------------------------------------------------------- differential


def test_identical_outputs_have_no_failures():
    rec = record(ok([3, 1]), {"a": ok([3, 1]), "b": ok([3, 1])})
    assert DifferentialTester().compare_record(rec, VERIFIED_INPUT) == []


def test_incorrect_ordering_is_output_mismatch():
    rec = record(ok([3, 1]), {"a": ok([3, 1]), "c": ok([1, 3])})
    failures = DifferentialTester().compare_record(rec, VERIFIED_INPUT)
    assert [(f.candidate_id, f.failure_type, f.confidence) for f in failures] == [
        ("c", "output_mismatch", "suspected")
    ]


def test_unexpected_exception_is_exception_mismatch():
    failures = DifferentialTester().compare_record(
        record(ok([3, 1]), {"a": err("TypeError")}), VERIFIED_INPUT
    )
    assert failures[0].failure_type == "exception_mismatch"
    different = DifferentialTester().compare_record(
        record(err("ValueError"), {"a": err("TypeError"), "b": err("ValueError")}), VERIFIED_INPUT
    )
    assert [f.candidate_id for f in different] == ["a"]


def test_timeout_is_observed():
    failures = DifferentialTester().compare_record(
        record(ok([3, 1]), {"a": ExecutionResult(status="timeout")}), VERIFIED_INPUT
    )
    assert failures[0].failure_type == "timeout"
    assert failures[0].confidence == "suspected"


def test_unverified_input_is_inconclusive():
    rec = record(ok([3, 1]), {"c": ok([1, 3])}, validity="uncertain")
    failures = DifferentialTester().compare_record(rec, TestEvidence())
    assert failures[0].confidence == "inconclusive"


def test_verified_expected_output_mismatch_is_confirmed_and_checks_reference():
    evidence = TestEvidence(input_verified=True, expected_output_verified=True, expected_output=[3, 1])
    rec = record(ok([1, 3]), {"a": ok([3, 1]), "c": ok([1, 3])})
    failures = DifferentialTester().compare_record(rec, evidence)
    by_id = {f.candidate_id: f for f in failures}
    assert set(by_id) == {"c", REFERENCE_ID}
    assert by_id["c"].confidence == "confirmed"
    assert by_id["c"].compared_against == "verified_expected"


def test_sandbox_error_is_not_counted():
    rec = record(ok([3, 1]), {"a": ExecutionResult(status="sandbox_error")})
    assert DifferentialTester().compare_record(rec, VERIFIED_INPUT) == []
    rec = record(ExecutionResult(status="sandbox_error"), {"a": ok([1])})
    assert DifferentialTester().compare_record(rec, VERIFIED_INPUT) == []


def test_input_mutation_and_property_violation():
    props = {
        REFERENCE_ID: [PropertyResult(property_id="P1", status="passed", execution=ok(True))],
        "c": [PropertyResult(property_id="P1", status="failed", execution=ok(False))],
    }
    rec = record(ok([3, 1], mutated=False), {"c": ok([3, 1], mutated=True)}, properties=props)
    evidence = TestEvidence(input_verified=True, verified_property_ids={"P1"})
    failures = DifferentialTester().compare_record(rec, evidence)
    kinds = {(f.failure_type, f.confidence) for f in failures}
    assert ("input_mutation", "suspected") in kinds
    assert ("property_violation", "confirmed") in kinds


def test_property_failed_by_reference_is_inconclusive():
    props = {
        REFERENCE_ID: [PropertyResult(property_id="P1", status="failed", execution=ok(False))],
        "c": [PropertyResult(property_id="P1", status="failed", execution=ok(False))],
    }
    rec = record(ok([1]), {"c": ok([1])}, properties=props)
    failures = DifferentialTester().compare_record(
        rec, TestEvidence(input_verified=True, verified_property_ids={"P1"})
    )
    assert [(f.failure_type, f.confidence) for f in failures] == [("property_violation", "inconclusive")]


# ------------------------------------------------------- mutation / minimizing


def test_mutator_is_deterministic_and_type_preserving():
    a = [InputMutator(7).mutate_inputs({"items": [5, 2, 5, 1], "flag": True}) for _ in range(1)]
    b = [InputMutator(7).mutate_inputs({"items": [5, 2, 5, 1], "flag": True}) for _ in range(1)]
    assert a == b
    mutator = InputMutator(1)
    for _ in range(50):
        mutated = mutator.mutate_inputs({"items": [5, 2, 5, 1], "flag": True, "name": "Ab"})
        assert isinstance(mutated["items"], list)
        assert type(mutated["flag"]) is bool
        assert isinstance(mutated["name"], str)


def test_minimizer_shrinks_while_preserving_failure():
    minimizer = CounterexampleMinimizer()

    def ordering_bug(inputs):
        items = inputs["items"]
        return list(dict.fromkeys(items)) != sorted(set(items))

    original = {"items": [8, 7, 6, 5, 4, 3, 2, 1, 8, 5]}
    minimized, attempts = minimizer.minimize(original, ordering_bug, max_attempts=60)
    assert ordering_bug(minimized)
    assert len(minimized["items"]) == 2
    assert minimizer.input_complexity(minimized) < minimizer.input_complexity(original)
    assert attempts <= 60


def test_minimizer_respects_budget():
    calls = []
    minimized, attempts = CounterexampleMinimizer().minimize(
        {"items": list(range(9))}, lambda i: calls.append(1) or False, max_attempts=4
    )
    assert attempts == 4 and len(calls) == 4
    assert minimized == {"items": list(range(9))}


# ------------------------------------------------------------ generator/prompt


def test_prompt_marks_code_untrusted_and_truncates():
    spec = spec_obj()
    prompt = build_adversarial_prompt(
        spec, {"a": "x" * 10_000}, REFERENCE, suite_obj(spec).input_domains, [], [], 5
    )
    assert "UNTRUSTED IMPLEMENTATION SOURCE CODE" in prompt
    assert "[truncated]" in prompt
    assert "provisional_reference" in prompt


def test_targeted_generator_filters_wrong_parameters():
    spec = spec_obj()
    client = FakeLLMClient({"tests": [
        {"inputs": {"items": [3, 1, 3]}, "rationale": "order"},
        {"inputs": {"values": [1]}},
        {"inputs": {"items": [2], "extra": 1}},
    ]})
    generator = TargetedGenerator(client=client)
    tests = generator.generate(spec, {"a": LOOP}, suite_obj(spec), [], count=5)
    assert [t.inputs for t in tests] == [{"items": [3, 1, 3]}]
    assert generator.last_rejected == 2


# ------------------------------------------------------------------ metrics


def test_metrics_are_none_without_verified_evidence():
    records = [record(ok([3, 1]), {"a": ok([3, 1]), "c": ok([1, 3])}, validity="uncertain")]
    failures = DifferentialTester().analyze(records)
    metrics = calculate_metrics(records, failures)
    assert metrics.failure_discovery_rate is None
    assert metrics.per_candidate["c"].confirmed_break_rate is None
    assert metrics.disagreement_rate == 1.0
    assert metrics.per_candidate["c"].inconclusive_failure_tests == 1


def test_metrics_confirmed_break_rate():
    records = [
        record(ok([1]), {"a": ok([1]), "c": ok([2])}, test_id="T1"),
        record(ok([1]), {"a": ok([1]), "c": ok([1])}, test_id="T2"),
    ]
    evidence = TestEvidence(input_verified=True, expected_output_verified=True, expected_output=[1])
    failures = DifferentialTester().analyze(records, {"T1": evidence, "T2": evidence})
    pairs = {(c, t) for c in ("a", "c") for t in ("T1", "T2")}
    metrics = calculate_metrics(records, failures, pairs)
    assert metrics.per_candidate["c"].confirmed_break_rate == 0.5
    assert metrics.per_candidate["a"].confirmed_break_rate == 0.0
    assert metrics.failure_discovery_rate == 0.5


# ------------------------------------------------------------ engine (offline)


def _baseline(spec, candidates, oracle, suite):
    return ExecutionOrchestrator(FakeSandbox()).execute_suite(
        spec, candidates, oracle, suite, max_tests=10, max_property_checks=100
    )


def test_engine_finds_and_minimizes_ordering_bug():
    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec)
    candidates = {"loop": LOOP, "sorted_set": SORTED_SET}
    baseline = _baseline(spec, candidates, oracle, suite)

    engine = AdaptiveTestingEngine(sandbox=FakeSandbox(), use_llm=False, seed=3)
    report = engine.evaluate(
        spec, candidates, oracle, suite, baseline,
        rounds=2, tests_per_round=4, max_minimizations=3, minimization_attempts=30,
    )

    assert report.comparison_policy.mode == "exact"
    assert report.run.llm_calls == 0
    assert report.metrics.adaptive_tests == len(report.run.adaptive_test_ids) > 0
    for test_id in report.run.adaptive_test_ids:
        rec = next(r for r in report.run.records if r.test_id == test_id)
        assert all(0 <= x <= 9 for x in rec.inputs["items"])  # domain-valid mutations

    bad = [f for f in report.run.failures if f.candidate_id == "sorted_set"]
    assert any(f.failure_type == "output_mismatch" for f in bad)
    assert any(f.failure_type == "property_violation" and f.confidence == "confirmed" for f in bad)
    assert not [f for f in report.run.failures if f.candidate_id == "loop"]

    minimized = [f for f in bad if f.minimized_input is not None]
    assert minimized and all(f.reproduced for f in minimized)
    assert all(len(f.minimized_input["items"]) == 2 for f in minimized)
    assert report.metrics.per_candidate["sorted_set"].confirmed_failure_tests > 0
    assert report.metrics.per_candidate["loop"].confirmed_break_rate == 0.0


def test_engine_uses_llm_inputs_and_survives_llm_errors():
    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec)
    candidates = {"loop": LOOP, "sorted_set": SORTED_SET}
    baseline = _baseline(spec, candidates, oracle, suite)

    client = FakeLLMClient({"tests": [
        {"inputs": {"items": [3, 1, 3]}},
        {"inputs": {"items": [1, 2, 3]}},          # duplicate of baseline -> rejected
        {"inputs": {"items": [-5, 99]}},           # out of domain, still executed
    ]})
    engine = AdaptiveTestingEngine(
        sandbox=FakeSandbox(), generator=TargetedGenerator(client=client), use_llm=True
    )
    run = engine.run(spec, candidates, oracle, suite, baseline, rounds=1, tests_per_round=6)
    assert run.llm_calls == 1 and run.llm_inputs_accepted == 2 and run.inputs_rejected == 1
    validities = {
        tuple(r.inputs["items"]): r.input_validity
        for r in run.records if r.test_id.startswith("ADV")
    }
    assert validities[(-5, 99)] == "out_of_domain"
    assert validities[(3, 1, 3)] == "uncertain"

    class Broken:
        model = "broken"
        def generate_json(self, *args):
            raise RuntimeError("rate limited")

    engine = AdaptiveTestingEngine(
        sandbox=FakeSandbox(), generator=TargetedGenerator(client=Broken()), use_llm=True
    )
    run = engine.run(spec, candidates, oracle, suite, baseline, rounds=1, tests_per_round=4)
    assert run.warnings and run.mutation_inputs_accepted > 0


def test_engine_validates_artifacts():
    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec)
    baseline = _baseline(spec, {"loop": LOOP}, oracle, suite)
    engine = AdaptiveTestingEngine(sandbox=FakeSandbox(), use_llm=False)
    with pytest.raises(ValueError, match="match the execution report"):
        engine.run(spec, {"other": LOOP}, oracle, suite, baseline)
    other = spec.model_copy(update={"title": "Other"})
    with pytest.raises(ValueError, match="mismatch"):
        engine.run(other, {"loop": LOOP}, oracle, suite, baseline)


# -------------------------------------------------------- Docker integration


@pytest.mark.docker
def test_engine_with_real_sandbox():
    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=3))
    try:
        sandbox.check_available()
    except (SandboxUnavailableError, OSError) as error:
        pytest.skip(f"Docker sandbox unavailable: {error}")

    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec, [[5, 2, 5, 1]])
    candidates = {"sorted_set": SORTED_SET}
    baseline = ExecutionOrchestrator(sandbox).execute_suite(
        spec, candidates, oracle, suite, max_tests=1, max_property_checks=0
    )
    engine = AdaptiveTestingEngine(sandbox=sandbox, use_llm=False)
    report = engine.evaluate(
        spec, candidates, oracle, suite, baseline,
        rounds=1, tests_per_round=2, max_minimizations=1, minimization_attempts=6,
    )
    failure = next(f for f in report.run.failures if f.test_id == "TC_0001")
    assert failure.failure_type == "output_mismatch"
    assert failure.reproduced is True
    assert failure.minimized_input is not None
