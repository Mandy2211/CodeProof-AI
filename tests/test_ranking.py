"""Tests for Module 11: gates, Pareto frontier, normalization, scoring, recommendation."""

from types import SimpleNamespace

import pytest

from backend.ranking.engine import RankingEngine
from backend.ranking.gates import EligibilityGate
from backend.ranking.normalizer import MetricNormalizer
from backend.ranking.pareto import ParetoOptimizer
from backend.ranking.scorer import WeightedScorer, validate_weights
from backend.schemas.ranking import CandidateMetrics, RankingConfig


def cand(cid, runtime, memory, sloc, cc, **overrides):
    values = dict(candidate_id=cid, model_name=f"model-{cid}", verified_tests=20, passed_verified_tests=20,
                  security_status="passed_scoped_checks", sloc=sloc, cyclomatic_complexity=cc,
                  median_runtime_ms=runtime, peak_memory_kb=memory, performance_complete=True,
                  representative_workload="list_n10000")
    values.update(overrides)
    return CandidateMetrics(**values)


def guide_candidates():
    """The guide's simulator: LLM C has a confirmed security violation."""
    return [
        cand("LLM A", 120, 80_000, 65, 12),
        cand("LLM B", 45, 48_000, 38, 7),
        cand("LLM C", 12, 20_000, 10, 3, security_status="failed"),
        cand("Rewrite A", 18, 40_000, 30, 5, candidate_type="rewrite", parent_candidate_id="LLM A",
             rewrite_status="provisionally_accepted", correctness_source="inherited:LLM A"),
        cand("Rewrite B", 30, 32_000, 16, 4, candidate_type="rewrite", parent_candidate_id="LLM B",
             rewrite_status="provisionally_accepted", correctness_source="inherited:LLM B"),
    ]


# ----------------------------------------------------------------- Pareto

def test_pareto_dominance():
    a = SimpleNamespace(candidate_id="A", median_runtime_ms=10, peak_memory_kb=20, sloc=15, cyclomatic_complexity=3)
    b = SimpleNamespace(candidate_id="B", median_runtime_ms=20, peak_memory_kb=40, sloc=30, cyclomatic_complexity=6)
    optimizer = ParetoOptimizer()
    assert optimizer.dominates(a, b) and not optimizer.dominates(b, a)
    assert [c.candidate_id for c in optimizer.frontier([a, b])] == ["A"]


def test_guide_frontier_runtime_vs_sloc():
    rows = {"A": (120, 65), "B": (45, 38), "C": (30, 22), "D": (18, 30), "E": (50, 15)}
    items = [SimpleNamespace(candidate_id=k, median_runtime_ms=r, sloc=s) for k, (r, s) in rows.items()]
    frontier = ParetoOptimizer(["median_runtime_ms", "sloc"]).frontier(items)
    assert sorted(c.candidate_id for c in frontier) == ["C", "D", "E"]


def test_noise_tolerance_prevents_spurious_dominance():
    a = SimpleNamespace(candidate_id="A", median_runtime_ms=0.003, sloc=10)
    b = SimpleNamespace(candidate_id="B", median_runtime_ms=0.006, sloc=10)
    strict = ParetoOptimizer(["median_runtime_ms", "sloc"])
    noisy = ParetoOptimizer(["median_runtime_ms", "sloc"], {"median_runtime_ms": (0.05, 0.01)})
    assert strict.dominates(a, b) and not noisy.dominates(a, b)


# ----------------------------------------------------------------- gates

def test_insecure_candidate_rejected():
    candidate = SimpleNamespace(candidate_id="candidate_1", confirmed_functional_failures=0, security_status="failed",
                                verified_tests=100, passed_verified_tests=100, unresolved_correctness_checks=0,
                                performance_complete=True, candidate_type="original", sloc=10,
                                cyclomatic_complexity=2, median_runtime_ms=1.0, peak_memory_kb=1.0)
    assert EligibilityGate().evaluate(candidate).status == "rejected"


@pytest.mark.parametrize("overrides,status,fragment", [
    ({"confirmed_functional_failures": 2}, "rejected", "confirmed functional"),
    ({"security_status": "review_required"}, "review_required", "security"),
    ({"suspected_functional_failures": 1}, "review_required", "disagree"),
    ({"security_status": "inconclusive"}, "insufficient_evidence", "Security checks incomplete"),
    ({"verified_tests": 3}, "insufficient_evidence", "verified"),
    ({"performance_complete": False, "median_runtime_ms": None}, "insufficient_evidence", "performance"),
    ({"candidate_type": "rewrite", "rewrite_status": "rejected"}, "rejected", "Rewrite rejected"),
])
def test_gate_outcomes(overrides, status, fragment):
    decision = EligibilityGate().evaluate(cand("X", 1.0, 10.0, 10, 2, **overrides))
    assert decision.status == status
    assert any(fragment.lower() in reason.lower() for reason in decision.reasons)


def test_fast_candidate_with_correctness_failure_is_rejected():
    report = RankingEngine().rank([cand("fast", 0.5, 1, 5, 1, confirmed_functional_failures=1),
                                   cand("slow", 50, 100, 40, 9)])
    assert report.decisions["fast"].status == "rejected"
    assert report.recommended_candidate_id == "slow"


# ----------------------------------------------------------------- normalization / scoring

def test_identical_values_do_not_divide_by_zero():
    items = [cand("A", 5, 5, 5, 5), cand("B", 5, 5, 5, 5)]
    normalized = MetricNormalizer().normalize(items)
    assert all(v == 1.0 for scores in normalized.values() for v in scores.values())
    report = RankingEngine().rank(items)
    assert [r.score for r in report.ranked] == [100.0, 100.0]
    assert report.recommended_candidate_id == "A"  # stable tie-break


def test_weights_validation():
    with pytest.raises(ValueError):
        WeightedScorer({"median_runtime_ms": 1.0, "beauty": 1.0})
    with pytest.raises(ValueError):
        validate_weights({"sloc": -1.0})
    assert validate_weights({"sloc": 2.0, "cyclomatic_complexity": 2.0}, ["sloc", "cyclomatic_complexity"]) == \
        {"sloc": 0.5, "cyclomatic_complexity": 0.5}


# ----------------------------------------------------------------- engine

def test_guide_simulator_balanced_ranking():
    report = RankingEngine().rank(guide_candidates())
    assert report.decisions["LLM C"].status == "rejected"
    assert "LLM C" not in report.eligible
    assert sorted(report.frontier) == ["Rewrite A", "Rewrite B"]
    assert report.recommended_candidate_id == "Rewrite B"
    scores = {r.candidate_id: r.score for r in report.ranked}
    assert scores["Rewrite B"] == pytest.approx(95.9, abs=0.1)
    assert scores["Rewrite A"] == pytest.approx(87.0, abs=0.1)
    assert scores["LLM A"] == 0.0
    rec = report.recommendation
    assert rec.candidate_id == "Rewrite B" and rec.improvements["sloc_reduction_pct"] == pytest.approx(57.9, abs=0.1)
    assert any("LLM C" in t and "excluded" in t for t in rec.trade_offs)


def test_preference_weights_change_ranking_where_tradeoffs_exist():
    speed = RankingEngine(weights={"median_runtime_ms": 1.0, "peak_memory_kb": 0, "sloc": 0,
                                   "cyclomatic_complexity": 0}).rank(guide_candidates())
    assert speed.recommended_candidate_id == "Rewrite A"
    simple = RankingEngine(weights={"median_runtime_ms": 0, "peak_memory_kb": 0, "sloc": 1.0,
                                    "cyclomatic_complexity": 0}).rank(guide_candidates())
    assert simple.recommended_candidate_id == "Rewrite B"


def test_all_candidates_rejected_gives_no_recommendation():
    report = RankingEngine().rank([cand("A", 1, 1, 1, 1, security_status="failed"),
                                   cand("B", 1, 1, 1, 1, confirmed_functional_failures=3)])
    assert report.recommended_candidate_id is None and report.ranked == []
    assert report.recommendation.candidate_id is None
    assert "No implementation" in report.recommendation.headline


def test_missing_performance_evidence_or_optional_performance():
    items = [cand("A", None, None, 10, 2, performance_complete=False), cand("B", None, None, 12, 3,
                                                                            performance_complete=False)]
    assert RankingEngine().rank(items).recommended_candidate_id is None
    relaxed = RankingEngine(RankingConfig(require_performance=False)).rank(items)
    assert relaxed.objectives == ["sloc", "cyclomatic_complexity"]
    assert relaxed.recommended_candidate_id == "A"


def test_dominated_candidate_reports_dominator():
    report = RankingEngine().rank([cand("good", 1, 1, 5, 1), cand("bad", 2, 2, 9, 3)])
    bad = next(r for r in report.ranked if r.candidate_id == "bad")
    assert not bad.pareto_optimal and bad.dominated_by == ["good"]
