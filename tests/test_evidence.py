"""Tests for evidence generation and the Module 5-11 integration (offline, fake sandbox)."""

import json
from pathlib import Path

import pytest

from backend.adversarial.engine import AdaptiveTestingEngine
from backend.evidence.report_generator import ReportGenerator, valid_evaluation_id
from backend.evidence.reproducibility import hash_json, hash_source, redact
from backend.execution.orchestrator import ExecutionOrchestrator
from backend.performance.engine import Implementation, PerformanceEngine
from backend.pipeline import assemble_final_report
from backend.quality.analyzer import CodeQualityAnalyzer
from backend.quality.comparison import compare_quality
from backend.ranking.aggregator import CandidateInfo, build_candidate_metrics, rewrite_speedups
from backend.ranking.engine import RankingEngine
from backend.schemas.evidence import FinalReport
from backend.schemas.quality import QualityEvaluation
from backend.schemas.ranking import RankingConfig
from backend.security.engine import SecurityEngine
from backend.simplification import accepted_rewrites
from backend.simplification.engine import SimplificationEngine
from tests.fakes import FakeSandbox
from tests.test_simplification import VERBOSE, oracle_obj, spec_obj, suite_obj

BUGGY = "def dedupe(items):\n    return sorted(set(items))\n"


@pytest.fixture(scope="module")
def evaluation(tmp_path_factory):
    spec = spec_obj()
    oracle, suite = oracle_obj(spec), suite_obj(spec)
    candidates = {"verbose": VERBOSE, "buggy": BUGGY}
    execution = ExecutionOrchestrator(FakeSandbox()).execute_suite(spec, candidates, oracle, suite, max_tests=8)
    adversarial = AdaptiveTestingEngine(sandbox=FakeSandbox(), use_llm=False).evaluate(
        spec, candidates, oracle, suite, execution, rounds=1, tests_per_round=4)
    analyzer = CodeQualityAnalyzer(use_ruff=False)
    reports = analyzer.analyze_all(candidates)
    quality = QualityEvaluation(reports=reports, comparison=compare_quality(reports))
    simplification = SimplificationEngine(sandbox=FakeSandbox(), use_llm=False, quality_analyzer=analyzer).evaluate(
        spec, oracle, suite, candidates, execution, adversarial, holdout_count=3)
    implementations = {cid: Implementation(code) for cid, code in candidates.items()}
    for rid, (parent, code) in accepted_rewrites(simplification).items():
        implementations[rid] = Implementation(code, "rewrite", parent)
    performance = PerformanceEngine(sandbox=FakeSandbox(), repetitions=3, warmup=1).evaluate(
        spec, oracle, suite, implementations, sizes=[50, 100, 300, 600, 1000], families=["resampled"],
        adversarial_report=adversarial)
    security = SecurityEngine(sandbox=FakeSandbox(), use_llm=False).evaluate_all(
        spec, oracle, suite, implementations, adversarial_report=adversarial)

    infos = {cid: CandidateInfo(code, f"model-{cid}") for cid, code in candidates.items()}
    for rid, impl in implementations.items():
        if impl.kind == "rewrite":
            infos[rid] = CandidateInfo(impl.source_code, "rewrite", "rewrite", impl.parent_candidate_id)
    metrics = build_candidate_metrics(infos, adversarial, quality.reports, simplification, performance, security)
    speedups = rewrite_speedups(performance)
    ranking = RankingEngine(RankingConfig(minimum_verified_tests=1)).rank(metrics, speedups)
    root = tmp_path_factory.mktemp("evals")
    report, directory = assemble_final_report(
        "a" * 32, spec, infos, ranking, speedups, oracle, suite, execution, adversarial, quality, simplification,
        performance, security, FakeSandbox(), {"reference": "m"}, [], None, {}, inspect_sandbox=False,
        report_generator=ReportGenerator(root / "evaluations", root / "final"))
    return dict(report=report, directory=directory, ranking=ranking, root=root, simplification=simplification)


def test_buggy_candidate_rejected_with_reproducible_evidence(evaluation):
    ranking, report = evaluation["ranking"], evaluation["report"]
    assert ranking.decisions["buggy"].status == "rejected"
    functional = [e for e in report.evidence if e.candidate_id == "buggy" and e.failure_type == "functional"
                  and e.confidence == "confirmed"]
    assert functional
    for record in functional:
        assert record.oracle_origin in ("user-provided expected output", "reviewed Module 3 property")
        assert record.source_code_hash == hash_source(BUGGY) and record.original_input
    minimized = [e for e in functional if e.minimized_input is not None]
    assert minimized and all(e.reproduced for e in minimized)
    # Disagreement with the (provisional) reference alone is only ever suspected.
    mismatch = next(e for e in report.evidence if e.candidate_id == "buggy" and "output_mismatch" in e.discovery_method)
    assert mismatch.confidence == "suspected" and mismatch.expected_output != mismatch.actual_output
    assert "reference" in mismatch.oracle_origin


def test_rewrite_inherits_correctness_and_is_ranked(evaluation):
    ranking = evaluation["ranking"]
    rewrite_id = next(cid for cid, m in ranking.candidates.items() if m.candidate_type == "rewrite"
                      and m.rewrite_status == "provisionally_accepted")
    metrics = ranking.candidates[rewrite_id]
    assert metrics.correctness_source == "inherited:verbose"
    assert metrics.verified_tests == ranking.candidates["verbose"].verified_tests
    assert metrics.performance_complete and metrics.security_status == "passed_scoped_checks"
    assert ranking.decisions[rewrite_id].status == "eligible"
    assert ranking.recommended_candidate_id in ranking.eligible


def test_evaluation_directory_is_complete_and_hashed(evaluation):
    directory: Path = evaluation["directory"]
    for name in ("specification.json", "manifest.json", "final_report.json", "counterexamples.json",
                 "oracle/reference.py", "tests/baseline.json", "tests/security.json",
                 "reports/correctness.json", "reports/security.json", "reports/ranking.json",
                 "candidates/verbose.py", "candidates/buggy.py"):
        assert (directory / name).is_file(), name
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    for relative, digest in manifest["files"].items():
        assert hash_source((directory / relative).read_text(encoding="utf-8")) == digest
    saved = FinalReport.model_validate_json((directory / "final_report.json").read_text(encoding="utf-8"))
    assert saved.ranking.recommended_candidate_id == evaluation["ranking"].recommended_candidate_id
    assert (evaluation["root"] / "final" / f"{'a' * 32}.json").is_file()


def test_summary_and_research_metrics(evaluation):
    report = evaluation["report"]
    assert report.summary["rejected"] >= 1 and report.summary["distinct_failure_cases"] >= 1
    metrics = report.research_metrics
    assert metrics.verified_failure_discovery_rate == 50.0
    assert metrics.simplification_acceptance_rate is not None
    assert report.environment.tool_versions["bandit"]


def test_aggregator_carries_parent_failures_into_rewrites(evaluation):
    ranking = evaluation["ranking"]
    buggy_rewrites = [m for m in ranking.candidates.values() if m.parent_candidate_id == "buggy"
                      and m.rewrite_status == "provisionally_accepted"]
    for metrics in buggy_rewrites:
        assert metrics.confirmed_functional_failures == ranking.candidates["buggy"].confirmed_functional_failures


def test_reproducibility_helpers():
    assert hash_json({"b": 1, "a": [1, 2]}) == hash_json({"a": [1, 2], "b": 1})
    assert valid_evaluation_id("0" * 32) and not valid_evaluation_id("../../etc") and not valid_evaluation_id("A" * 32)
    with pytest.raises(ValueError):
        ReportGenerator().evaluation_dir("../escape")
    cleaned = redact({"note": "key sk-abcdefghijklmnopqrstuv", "list": ["api_key = ABCDEFGHIJKLMNOP"]})
    assert "sk-" not in cleaned["note"] and "ABCDEFGHIJKLMNOP" not in cleaned["list"][0]
