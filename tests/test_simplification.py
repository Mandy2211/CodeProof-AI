"""Tests for Module 8: Verification-Guided Code Simplification (offline, fake sandbox)."""

import ast
import hashlib

import pytest

from backend.execution.orchestrator import ExecutionOrchestrator
from backend.quality.analyzer import CodeQualityAnalyzer
from backend.schemas.execution import ExecutionResult, PropertyResult
from backend.schemas.oracle import OracleBundle, OracleProperty, OracleReview, ReferenceImplementation
from backend.schemas.specification import ExampleCase, ParameterSpec, SoftwareSpecification
from backend.schemas.simplification import VerificationResult
from backend.schemas.test_suite import GeneratedTestCase, InputDomain, TestSuite
from backend.simplification.ast_transformer import ASTSimplifier
from backend.simplification.comparator import percentage_reduction, structural_delta
from backend.simplification.engine import SimplificationEngine
from backend.simplification.generator import SimplificationGenerator
from backend.simplification.opportunity_detector import OpportunityDetector
from backend.simplification.regression_suite import build_regression_suite
from backend.simplification.validator import RewriteValidator
from backend.simplification.verifier import RegressionVerifier
from tests.fakes import FakeLLMClient, FakeSandbox


REFERENCE = "def dedupe(items):\n    return list(dict.fromkeys(items))\n"
VERBOSE = (
    "def dedupe(items):\n"
    "    result = []\n"
    "    seen = set()\n"
    "    for item in items:\n"
    "        if item not in seen:\n"
    "            seen.add(item)\n"
    "            result.append(item)\n"
    "    output = result\n"
    "    return output\n"
)
ORDER_PROPERTY = (
    "def check(candidate, inputs):\n"
    "    out = candidate(**inputs)\n"
    "    firsts = [x for i, x in enumerate(inputs['items']) if x not in inputs['items'][:i]]\n"
    "    return out == firsts\n"
)


def spec_obj():
    return SoftwareSpecification(
        title="Dedupe", original_requirement="Remove duplicates preserving order",
        description="Remove duplicates while preserving order", task_type="data_processing",
        entry_point="dedupe",
        parameters=[ParameterSpec(name="items", data_type="list[int]", description="values")],
        return_type="list[int]", return_description="deduplicated",
        functional_requirements=["Preserve order"],
        examples=[ExampleCase(description="e", inputs={"items": [4, 4, 1]}, expected_output=[4, 1],
                              source="user_provided")],
        execution_type="pure_function",
    )


def h(spec):
    return hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()


def oracle_obj(spec):
    return OracleBundle(
        specification_hash=h(spec), reference_model="m", property_model="m", reviewer_model="m",
        reference=ReferenceImplementation(source_code=REFERENCE, explanation="r"),
        properties=[OracleProperty(property_id="P001", description="order", requirement="order",
                                   category="functional", assertion_code=ORDER_PROPERTY)],
        review=OracleReview(verdict="acceptable"), status="reviewed",
    )


def suite_obj(spec):
    items = [[3, 1, 3], [1, 1, 2], [5, 2, 5, 1], [9, 8, 7], [2, 2, 2, 2], [6, 0, 6], [], [7]]
    return TestSuite(
        specification_hash=h(spec), generation_model="m", seed=1,
        input_domains={"items": InputDomain(data_type="list", max_size=12,
                                            items=InputDomain(data_type="integer", min_value=0, max_value=9))},
        test_cases=[
            GeneratedTestCase(test_id=f"TC_{i:04d}", inputs={"items": v}, category="normal",
                              description="t", target_properties=["P001"], input_validity="valid")
            for i, v in enumerate(items, start=1)
        ],
        potential_failure_modes=[],
    )


@pytest.fixture
def artifacts():
    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec)
    candidates = {"verbose": VERBOSE}
    report = ExecutionOrchestrator(FakeSandbox()).execute_suite(
        spec, candidates, oracle, suite, max_tests=5, max_property_checks=20
    )
    return spec, oracle, suite, candidates, report


def engine_with(rewrite_code, sandbox=None):
    client = FakeLLMClient({"source_code": rewrite_code, "explanation": "simpler"})
    return SimplificationEngine(
        sandbox=sandbox or FakeSandbox(),
        generator=SimplificationGenerator(client=client),
        quality_analyzer=CodeQualityAnalyzer(use_ruff=False),
    ), client


def run_llm(artifacts, rewrite_code, sandbox=None):
    spec, oracle, suite, candidates, report = artifacts
    engine, client = engine_with(rewrite_code, sandbox)
    evaluation = engine.evaluate(spec, oracle, suite, candidates, report, holdout_count=3)
    llm = [e for e in evaluation.reports["verbose"].evaluations if e.rewrite.strategy == "llm"]
    return evaluation, llm[0] if llm else None, client


# ------------------------------------------------------------- AST simplifier


def test_boolean_simplification():
    source = "def check(x):\n    if x:\n        return True\n    else:\n        return False\n"
    rewritten, changes = ASTSimplifier().simplify(source)
    assert changes
    assert not any(isinstance(node, ast.If) for node in ast.walk(ast.parse(rewritten)))
    assert "bool(x)" in rewritten


def test_inverted_and_no_else_forms():
    rewritten, changes = ASTSimplifier().simplify(
        "def f(x):\n    if x > 1:\n        return False\n    return True\n"
    )
    assert "return not x > 1" in rewritten and len(changes) == 1


def test_variable_inlining_guards():
    simplifier = ASTSimplifier()
    assert simplifier.simplify("def f(a):\n    t = a * 2\n    return t\n")[1]
    # global, self-reference and closure capture must be left alone
    for code in (
        "def f():\n    global t\n    t = 1\n    return t\n",
        "def f(t):\n    t = t + 1\n    return t\n",
        "def f(a):\n    g = lambda: t\n    t = a\n    return t\n",
        "t = 1\n",
    ):
        assert simplifier.simplify(code)[1] == []


def test_shadowed_bool_uses_not_not():
    rewritten, _ = ASTSimplifier().simplify(
        "bool = int\ndef f(c):\n    if c:\n        return True\n    return False\n"
    )
    assert "not not c" in rewritten


def test_identical_branches_not_removed():
    code = "def f(x):\n    if expensive(x):\n        return 10\n    else:\n        return 10\n"
    assert ASTSimplifier().simplify(code)[1] == []


# ----------------------------------------------------------- detector/validator


def test_opportunities_come_from_quality_report():
    report = CodeQualityAnalyzer(use_ruff=False).analyze(VERBOSE, "verbose")
    categories = [o.category for o in OpportunityDetector().detect(report)]
    assert "RED002" in categories


def test_validator_rejects_bad_rewrites():
    validator = RewriteValidator()
    spec = spec_obj()
    assert validator.validate(VERBOSE, REFERENCE, spec) == []
    assert "Syntax error" in validator.validate(VERBOSE, "def dedupe(items:\n", spec)[0]
    assert "signature" in validator.validate(VERBOSE, "def dedupe(values):\n    return values\n", spec)[0]
    assert "signature" in validator.validate(VERBOSE, "def dedupe(items, x=1):\n    return items\n", spec)[0]
    assert "not defined" in validator.validate(VERBOSE, "def other(items):\n    return items\n", spec)[0]
    assert "dependencies" in validator.validate(
        VERBOSE, "import numpy\ndef dedupe(items):\n    return items\n", spec
    )[0]
    assert "disallowed" in validator.validate(
        VERBOSE, "def dedupe(items):\n    return eval('items')\n", spec
    )[0]


def test_structural_delta_policy():
    analyzer = CodeQualityAnalyzer(use_ruff=False)
    old, new = analyzer.analyze(VERBOSE), analyzer.analyze(REFERENCE)
    delta = structural_delta(old, new)
    assert delta.improved and delta.sloc_reduction_pct > 50
    assert not structural_delta(old, old).improved
    assert percentage_reduction(0, 5) == 0.0


# ---------------------------------------------------------------- verifier


def ok(output, mutated=False, post=None):
    return ExecutionResult(status="success", output=output, input_mutated=mutated, post_execution_inputs=post)


def test_equivalence_rules():
    verifier = RegressionVerifier(FakeSandbox())
    assert verifier.equivalent(ok([1]), ok([1]))[0] is True
    assert verifier.equivalent(ok([1]), ok([2]))[0] is False
    assert verifier.equivalent(ok([1]), ExecutionResult(status="runtime_error", error_type="E"))[0] is False
    assert verifier.equivalent(ok([1]), ExecutionResult(status="sandbox_error"))[0] is None
    assert verifier.equivalent(ok([1]), ExecutionResult(status="timeout"))[0] is False
    assert verifier.equivalent(ok(None, True, {"x": [1]}), ok(None, True, {"x": [2]}))[0] is False
    assert verifier.equivalent(ok(None, False), ok(None, True, {"x": [1]}))[0] is False


def test_regression_suite_has_holdout_and_reuses_results(artifacts):
    spec, oracle, suite, candidates, report = artifacts
    context = build_regression_suite(spec, suite, report, holdout_count=3)
    sources = [t.source for t in context.tests]
    assert sources[0] == "user_example"
    assert context.holdout_size == 3
    holdout_inputs = [t.inputs for t in context.tests if t.holdout]
    executed = [r.inputs for r in report.records]
    assert not any(inputs in executed for inputs in holdout_inputs)
    assert len(context.known_results["verbose"]) == len(report.records)
    assert context.property_history["verbose"]


def test_property_regression_detected():
    verifier = RegressionVerifier(FakeSandbox())
    history = [({"items": [3, 1, 3]}, PropertyResult(property_id="P001", status="passed", execution=ok(True)))]
    props = {"P001": oracle_obj(spec_obj()).properties[0]}
    result = verifier.verify_properties("def dedupe(items):\n    return sorted(set(items))\n",
                                        "dedupe", history, props, VerificationResult())
    assert result.property_checks_run == 1 and result.property_regressions


def test_property_baseline_built_when_no_history():
    verifier = RegressionVerifier(FakeSandbox())
    props = {"P001": oracle_obj(spec_obj()).properties[0]}
    result = verifier.verify_properties(
        "def dedupe(items):\n    return sorted(set(items))\n", "dedupe", [], props,
        VerificationResult(), original_code=REFERENCE,
        baseline_inputs=[{"items": [3, 1, 3]}, {"items": [5, 2, 5, 1]}],
    )
    assert result.property_checks_run == 2 and len(result.property_regressions) == 2


# ------------------------------------------------------------------- engine


def test_correct_simplification_is_provisionally_accepted(artifacts):
    evaluation, llm, client = run_llm(artifacts, REFERENCE)
    assert llm.status == "provisionally_accepted", llm.reasons
    assert llm.checks["regression_preserved"] and llm.checks["properties_preserved"]
    assert llm.checks["performance_verified"] is None
    assert llm.verification.holdout_tests_run == 3
    assert evaluation.reports["verbose"].best_rewrite_id in ("verbose__llm", "verbose__ast")
    # The rewriting LLM sees no test inputs at all here (no counterexamples were given),
    # so holdout inputs cannot leak into the prompt.
    assert '"counterexamples": []' in client.prompts[0]
    assert "already_tested" not in client.prompts[0]


def test_ast_rewrite_is_generated_and_verified(artifacts):
    evaluation, _, _ = run_llm(artifacts, REFERENCE)
    ast_eval = next(e for e in evaluation.reports["verbose"].evaluations if e.rewrite.strategy == "ast")
    assert ast_eval.rewrite.transformations
    assert ast_eval.status == "provisionally_accepted"


def test_shorter_but_wrong_rewrite_is_rejected(artifacts):
    _, llm, _ = run_llm(artifacts, "def dedupe(items):\n    return sorted(set(items))\n")
    assert llm.status == "rejected"
    assert llm.checks["regression_preserved"] is False
    assert llm.verification.failures[0].reason == "output differs"


def test_changed_input_state_is_rejected(artifacts):
    code = "def dedupe(items):\n    items[:] = list(dict.fromkeys(items))\n    return list(items)\n"
    _, llm, _ = run_llm(artifacts, code)
    assert llm.status == "rejected"
    assert any("input" in reason for reason in llm.reasons)


def test_invalid_syntax_and_signature_rejected_without_execution(artifacts):
    sandbox = FakeSandbox()
    _, llm, _ = run_llm(artifacts, "def dedupe(items:\n", sandbox)
    assert llm.status == "rejected" and llm.checks == {"static_validation": False}
    _, llm, _ = run_llm(artifacts, "def dedupe(values):\n    return list(dict.fromkeys(values))\n")
    assert llm.status == "rejected" and "signature" in llm.reasons[0]


def test_no_opportunity_preserves_original(artifacts):
    spec, oracle, suite, _, report = artifacts
    engine = SimplificationEngine(sandbox=FakeSandbox(), use_llm=False,
                                  quality_analyzer=CodeQualityAnalyzer(use_ruff=False))
    result = engine.run("ref", REFERENCE, spec, oracle,
                        build_regression_suite(spec, suite, report), RegressionVerifier(FakeSandbox()))
    assert result.evaluations == [] and result.best_rewrite_id is None
    assert "original preserved" in result.warnings[0]


def test_sandbox_failure_is_inconclusive(artifacts):
    def broken(request):
        if "fromkeys" in request.source_code and request.mode == "function":
            return ExecutionResult(status="sandbox_error", error_message="docker down")
        return None

    spec, oracle, suite, candidates, report = artifacts
    engine, _ = engine_with(REFERENCE, FakeSandbox(broken))
    engine.use_llm = True
    evaluation = engine.evaluate(spec, oracle, suite, candidates, report, holdout_count=3)
    llm = next(e for e in evaluation.reports["verbose"].evaluations if e.rewrite.strategy == "llm")
    assert llm.status == "inconclusive"


def test_llm_failure_does_not_stop_engine(artifacts):
    spec, oracle, suite, candidates, report = artifacts
    engine = SimplificationEngine(
        sandbox=FakeSandbox(),
        generator=SimplificationGenerator(client=FakeLLMClient(RuntimeError("rate limited"))),
        quality_analyzer=CodeQualityAnalyzer(use_ruff=False),
    )
    evaluation = engine.evaluate(spec, oracle, suite, candidates, report, holdout_count=2)
    result = evaluation.reports["verbose"]
    assert any("LLM rewrite failed" in w for w in result.warnings)
    assert [e.rewrite.strategy for e in result.evaluations] == ["ast"]


def test_mismatched_artifacts_rejected(artifacts):
    spec, oracle, suite, candidates, report = artifacts
    other = spec.model_copy(update={"title": "Other"})
    with pytest.raises(ValueError, match="mismatch"):
        SimplificationEngine(sandbox=FakeSandbox(), use_llm=False).evaluate(
            other, oracle, suite, candidates, report
        )
