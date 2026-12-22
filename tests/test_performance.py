"""Tests for Module 9: Runtime & Memory Performance Analysis."""

import hashlib
import math

import pytest

from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.performance.comparator import compare_performance
from backend.performance.complexity_estimator import ComplexityEstimator
from backend.performance.engine import PROFILING_CONFIG, Implementation, PerformanceEngine
from backend.performance.input_scaler import DynamicInputScaler, UnsupportedWorkload
from backend.schemas.execution import ExecutionResult
from backend.schemas.oracle import OracleBundle, OracleReview, ReferenceImplementation
from backend.schemas.performance import PerformanceMeasurement, PerformanceReport
from backend.schemas.specification import ParameterSpec, SoftwareSpecification
from backend.schemas.test_suite import GeneratedTestCase, InputDomain, TestSuite
from tests.fakes import FakeSandbox, worker


QUADRATIC = (
    "def dedupe(items):\n"
    "    result = []\n"
    "    for item in items:\n"
    "        if item not in result:\n"
    "            result.append(item)\n"
    "    return result\n"
)
LINEAR = "def dedupe(items):\n    return list(dict.fromkeys(items))\n"
WRONG = "def dedupe(items):\n    return sorted(set(items))\n"
SIZES = [10, 30, 100, 300, 1000]


def spec_obj():
    return SoftwareSpecification(
        title="Dedupe", original_requirement="r", description="d", task_type="data_processing",
        entry_point="dedupe",
        parameters=[ParameterSpec(name="items", data_type="list[int]", description="v")],
        return_type="list[int]", return_description="r", functional_requirements=["order"],
        execution_type="pure_function",
    )


def h(spec):
    return hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()


def suite_obj(spec, domains=None, cases=None):
    domains = domains or {"items": InputDomain(
        data_type="list", max_size=20, items=InputDomain(data_type="integer", min_value=0, max_value=100_000))}
    cases = cases if cases is not None else [{"items": [5, 3, 5, 1]}]
    return TestSuite(
        specification_hash=h(spec), generation_model="m", seed=1, input_domains=domains,
        test_cases=[
            GeneratedTestCase(test_id=f"TC_{i}", inputs=inputs, category="normal", description="t",
                              input_validity="valid")
            for i, inputs in enumerate(cases)
        ],
        potential_failure_modes=[],
    )


def oracle_obj(spec):
    return OracleBundle(
        specification_hash=h(spec), reference_model="m", property_model="m", reviewer_model="m",
        reference=ReferenceImplementation(source_code=LINEAR, explanation="r"),
        properties=[], review=OracleReview(verdict="acceptable"), status="reviewed",
    )


def measurement(n, runtime, status="success", family="synthetic"):
    return PerformanceMeasurement(workload_id=f"{family}_n{n}", family=family, input_size=n,
                                  status=status, median_runtime_ms=runtime)


# --------------------------------------------------------------------- scaler


def test_dimension_selection_prefers_collections():
    spec = spec_obj()
    domains = {
        "limit": InputDomain(data_type="integer", min_value=0, max_value=50),
        "items": InputDomain(data_type="list", items=InputDomain(data_type="integer")),
    }
    dimension = DynamicInputScaler().select_dimension(suite_obj(spec, domains, [{"limit": 1, "items": [1]}]))
    assert dimension.parameter_path == ["items"] and dimension.scaling_type == "list_length"


def test_identical_workloads_are_deterministic_and_valid():
    suite = suite_obj(spec_obj())
    scaler = DynamicInputScaler(seed=3)
    dimension = scaler.select_dimension(suite, sizes=SIZES)
    first, _ = scaler.generate(suite, dimension)
    second, _ = DynamicInputScaler(seed=3).generate(suite, dimension)
    assert [w.model_dump() for w in first] == [w.model_dump() for w in second]
    families = {w.family for w in first}
    assert families == {"resampled", "distinct", "sorted"}
    distinct = next(w for w in first if w.workload_id == "distinct_n1000")
    assert len(set(distinct.inputs["items"])) == 1000
    assert all(len(w.inputs["items"]) == w.input_size for w in first)


def test_no_valid_seed_rejects_scaling():
    spec = spec_obj()
    with pytest.raises(UnsupportedWorkload, match="seed"):
        scaler = DynamicInputScaler()
        suite = suite_obj(spec, cases=[{"items": [-5]}])  # violates min_value 0
        scaler.generate(suite, scaler.select_dimension(suite))


def test_unsupported_dimension_reported():
    spec = spec_obj()
    suite = suite_obj(spec, {"flag": InputDomain(data_type="boolean")}, [{"flag": True}])
    with pytest.raises(UnsupportedWorkload):
        DynamicInputScaler().select_dimension(suite)
    narrow = suite_obj(spec, {"n": InputDomain(data_type="integer", min_value=0, max_value=5)}, [{"n": 1}])
    with pytest.raises(UnsupportedWorkload, match="narrow"):
        DynamicInputScaler().select_dimension(narrow)


def test_string_and_integer_dimensions():
    spec = spec_obj()
    text = suite_obj(spec, {"text": InputDomain(data_type="string", alphabet="ab")}, [{"text": "abba"}])
    scaler = DynamicInputScaler()
    workloads, _ = scaler.generate(text, scaler.select_dimension(text, sizes=[10, 100]))
    assert {w.family for w in workloads} == {"random", "repeated"}
    assert all(set(w.inputs["text"]) <= {"a", "b"} for w in workloads)

    number = suite_obj(spec, {"n": InputDomain(data_type="integer", min_value=0, max_value=500)}, [{"n": 3}])
    dimension = scaler.select_dimension(number)
    assert dimension.suggested_sizes == [10, 30, 100, 300]


# ------------------------------------------------------------------ estimator


def test_quadratic_growth():
    result = ComplexityEstimator().estimate(
        [measurement(n, 0.0001 * n * n) for n in [100, 500, 1000, 5000, 10000]]
    )
    assert result.estimated_growth == "O(n^2)"
    assert result.empirical_exponent == pytest.approx(2.0, abs=0.01)


def test_linear_growth_with_noise():
    noise = [1.05, 0.95, 1.1, 0.92, 1.03]
    result = ComplexityEstimator().estimate(
        [measurement(n, 0.002 * n * k + 0.01) for n, k in zip([100, 300, 1000, 3000, 10000], noise)]
    )
    assert result.estimated_growth == "O(n)" or (result.ambiguous and "O(n)" in (result.estimated_growth, result.runner_up))


def test_insufficient_points_gives_no_estimate():
    estimator = ComplexityEstimator()
    few = estimator.estimate([measurement(n, n) for n in [100, 1000, 10000]])
    assert few.estimated_growth is None and "at least" in few.reason
    narrow = estimator.estimate([measurement(n, n) for n in [100, 120, 140, 160, 180]])
    assert narrow.estimated_growth is None and "10x" in narrow.reason
    failed = estimator.estimate([measurement(n, None, "timeout") for n in [100, 300, 1000, 3000, 10000]])
    assert failed.estimated_growth is None


# ------------------------------------------------------------------ comparator


def test_comparison_keeps_failures_visible():
    def report(rid, rows):
        return PerformanceReport(implementation_id=rid, kind="original",
                                 measurements=[measurement(n, t, s) for n, t, s in rows])

    old = report("a", [(10, 4.0, "success"), (100, 40.0, "success"), (1000, 400.0, "success")])
    new = report("b", [(10, 2.0, "success"), (100, 10.0, "success"), (1000, None, "timeout")])
    comparison = compare_performance(old, new)
    assert comparison.median_speedup == 3.0
    assert comparison.largest_size_speedup == 4.0
    assert comparison.regressions == ["synthetic_n1000: timeout"]


def test_sub_resolution_timings_give_no_speedup():
    old = PerformanceReport(implementation_id="a", kind="original",
                            measurements=[measurement(n, 0.004) for n in (10, 100)])
    new = PerformanceReport(implementation_id="b", kind="rewrite",
                            measurements=[measurement(n, 0.002) for n in (10, 100)])
    comparison = compare_performance(old, new)
    assert comparison.median_speedup is None and comparison.below_resolution == 2


# ------------------------------------------------------- worker profile mode


def test_worker_profile_mode():
    result = worker.profile({"source_code": LINEAR, "entry_point": "dedupe",
                             "inputs": {"items": [3, 1, 3]}, "repetitions": 5, "warmup": 1})
    assert result["status"] == "success"
    assert len(result["runtime_samples_ms"]) == 5
    assert result["output"] == [3, 1] and result["output_digest"]
    assert result["peak_memory_kb"] is not None and result["input_mutated"] is False


def test_worker_profile_records_memory_failure():
    code = "def dedupe(items):\n    raise MemoryError()\n"
    result = worker.profile({"source_code": code, "entry_point": "dedupe", "inputs": {"items": []}})
    assert result["status"] == "resource_limit"


# --------------------------------------------------------------------- engine


def _engine(overrides=None):
    return PerformanceEngine(sandbox=FakeSandbox(overrides), repetitions=3, warmup=1)


def test_engine_profiles_shared_workloads_and_flags_wrong_output():
    spec = spec_obj()
    evaluation = _engine().evaluate(
        spec, oracle_obj(spec), suite_obj(spec),
        {"quadratic": Implementation(QUADRATIC), "linear": Implementation(LINEAR, "rewrite", "quadratic"),
         "wrong": Implementation(WRONG)},
        sizes=SIZES, families=["distinct"],
    )
    ids = {rid: [m.workload_id for m in r.measurements] for rid, r in evaluation.reports.items()}
    assert len({tuple(v) for v in ids.values()}) == 1  # identical workloads for everyone
    assert evaluation.reports["wrong"].functional_mismatches > 0
    assert not evaluation.reports["wrong"].eligible
    assert evaluation.reports["quadratic"].eligible and evaluation.reports["linear"].eligible
    assert not evaluation.reports["__reference__"].eligible
    comparison = evaluation.rewrite_comparisons[0]
    assert comparison.other_id == "linear" and comparison.baseline_id == "quadratic"
    assert "wrong" not in evaluation.fastest_at_largest_size["distinct_n1000"]
    estimate = evaluation.reports["quadratic"].complexity["distinct"]
    assert estimate.points_used == 5


def test_engine_records_timeouts_and_skips_larger_sizes():
    def slow(request):
        if request.mode == "profile" and "result" in request.source_code and len(request.inputs["items"]) >= 300:
            return ExecutionResult(status="timeout", error_type="ExecutionTimeout")
        return None

    spec = spec_obj()
    evaluation = _engine(slow).evaluate(
        spec, oracle_obj(spec), suite_obj(spec), {"quadratic": Implementation(QUADRATIC)},
        sizes=SIZES, families=["distinct"], include_reference=False,
    )
    statuses = [m.status for m in evaluation.reports["quadratic"].measurements]
    assert statuses == ["success", "success", "success", "timeout", "skipped_after_timeout"]
    assert evaluation.reports["quadratic"].failed_workloads == 2
    assert evaluation.reports["quadratic"].complexity["distinct"].estimated_growth is None


def test_engine_reports_unsupported_dimension():
    spec = spec_obj()
    suite = suite_obj(spec, {"flag": InputDomain(data_type="boolean")}, [{"flag": True}])
    evaluation = _engine().evaluate(spec, oracle_obj(spec), suite, {"a": Implementation(LINEAR)})
    assert evaluation.unsupported_reason and evaluation.reports == {}


# ---------------------------------------------------------- Docker integration


@pytest.mark.docker
def test_real_profiling_separates_quadratic_from_linear():
    sandbox = DockerSandbox(config=PROFILING_CONFIG)
    try:
        sandbox.check_available()
    except (SandboxUnavailableError, OSError) as error:
        pytest.skip(f"Docker sandbox unavailable: {error}")
    spec = spec_obj()
    evaluation = PerformanceEngine(sandbox=sandbox, repetitions=3, warmup=1).evaluate(
        spec, oracle_obj(spec), suite_obj(spec),
        {"quadratic": Implementation(QUADRATIC), "linear": Implementation(LINEAR, "rewrite", "quadratic")},
        sizes=[250, 500, 1000, 2000, 4000], families=["distinct"], include_reference=False,
    )
    comparison = evaluation.rewrite_comparisons[0]
    assert comparison.largest_size_speedup > 10
    quadratic = evaluation.reports["quadratic"].complexity["distinct"]
    linear = evaluation.reports["linear"].complexity["distinct"]
    assert quadratic.empirical_exponent > linear.empirical_exponent + 0.5
    assert not math.isnan(quadratic.empirical_exponent)
