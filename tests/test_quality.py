"""Tests for Module 7: AST & Structural Complexity Analysis (static, nothing executed)."""

import pytest

from backend.quality.analyzer import MAX_SOURCE_BYTES, CodeQualityAnalyzer
from backend.quality.ast_analyzer import ASTAnalyzer
from backend.quality.comparison import compare_quality, eligible_from_adversarial
from backend.quality.complexity import ComplexityAnalyzer
from backend.quality.lint_analyzer import RuffAnalyzer
from backend.quality.redundancy import RedundancyAnalyzer
from backend.schemas.adversarial import (
    AdaptiveRunResult,
    AdversarialReport,
    CandidateReliability,
    ComparisonPolicy,
    ReliabilityMetrics,
)


VERBOSE = (
    "def count_positive(numbers):\n"
    "    count = 0\n"
    "    for number in numbers:\n"
    "        if number > 0:\n"
    "            count = count + 1\n"
    "    return count\n"
)
CONCISE = "def count_positive(numbers):\n    return sum(1 for n in numbers if n > 0)\n"
LAMBDA = "def count_positive(numbers):\n    return len(list(filter(lambda x:x>0,numbers)))\n"


def _codes(issues):
    return [issue.code for issue in issues]


# --------------------------------------------------------------------- AST


def test_function_count():
    assert ASTAnalyzer().analyze("def add(a, b): return a + b").function_count == 1


def test_loop_detection():
    code = "def solve(items):\n    for item in items:\n        print(item)\n"
    assert ASTAnalyzer().analyze(code).loop_count == 1


def test_structural_counts_distinguish_equal_sloc():
    concise, compact = ASTAnalyzer().analyze(CONCISE), ASTAnalyzer().analyze(LAMBDA)
    assert concise.comprehension_count == 1 and concise.lambda_count == 0
    assert compact.lambda_count == 1 and compact.comprehension_count == 0


def test_control_nesting_ignores_elif_and_resets_per_function():
    code = (
        "def f(x):\n"
        "    if x == 1:\n"
        "        return 1\n"
        "    elif x == 2:\n"
        "        return 2\n"
        "    elif x == 3:\n"
        "        return 3\n"
        "    return 0\n"
        "\n"
        "def g(items):\n"
        "    for a in items:\n"
        "        for b in a:\n"
        "            if b:\n"
        "                print(b)\n"
    )
    metrics = ASTAnalyzer().analyze(code)
    assert metrics.maximum_control_nesting == 3
    assert metrics.branch_count == 4


def test_ast_depth_handles_deep_code():
    code = "x = " + "(" * 150 + "1" + ")" * 150
    assert ASTAnalyzer().analyze(code).maximum_ast_depth >= 3


# --------------------------------------------------------------- complexity


def test_sloc_excludes_comments_and_docstrings():
    documented = (
        "# Add two values\n"
        "def add(a, b):\n"
        '    """Return the sum."""\n'
        "\n"
        "    return a + b\n"
    )
    plain = "def add(a,b):\n    return a+b\n"
    assert ComplexityAnalyzer().analyze(documented).sloc == ComplexityAnalyzer().analyze(plain).sloc == 2


def test_cyclomatic_complexity():
    simple = ComplexityAnalyzer().analyze("def f(x):\n    return x\n")
    branched = ComplexityAnalyzer().analyze(
        "def f(x):\n    if x:\n        return 1\n    return 0\n"
    )
    assert simple.maximum_cyclomatic_complexity == 1
    assert branched.maximum_cyclomatic_complexity == 2
    assert branched.complexity_rank == "A"


def test_class_blocks_not_double_counted():
    code = (
        "class A:\n"
        "    def m(self, y):\n"
        "        if y:\n"
        "            return 1\n"
        "        return 0\n"
    )
    metrics = ComplexityAnalyzer().analyze(code)
    assert metrics.function_complexities == {"A.m": 2}


# --------------------------------------------------------------- redundancy


def test_redundant_boolean_return():
    with_else = "def f(x):\n    if x > 0:\n        return True\n    else:\n        return False\n"
    without_else = "def f(x):\n    if x > 0:\n        return True\n    return False\n"
    assert "RED001" in _codes(RedundancyAnalyzer().analyze(with_else))
    assert "RED001" in _codes(RedundancyAnalyzer().analyze(without_else))


def test_intermediate_assignment():
    code = "def f(a, b):\n    result = a + b\n    return result\n"
    assert _codes(RedundancyAnalyzer().analyze(code)) == ["RED002"]


def test_identical_branches_and_bool_comparison():
    code = (
        "def f(flag, x):\n"
        "    if flag:\n"
        "        return 10\n"
        "    else:\n"
        "        return 10\n"
        "\n"
        "def g(x):\n"
        "    return 1 if x == True else 1\n"
    )
    codes = _codes(RedundancyAnalyzer().analyze(code))
    assert codes.count("RED003") == 2
    assert "RED005" in codes


def test_duplicate_blocks_reported_once_at_outermost_level():
    block = (
        "    for item in items:\n"
        "        if item > limit:\n"
        "            total = total + item * 2\n"
    )
    code = "def f(items, limit):\n    total = 0\n" + block + block + "    return total\n"
    issues = [i for i in RedundancyAnalyzer().analyze(code) if i.code == "RED004"]
    assert len(issues) == 1
    assert "2 times" in issues[0].message


def test_clean_code_has_no_redundancy():
    assert RedundancyAnalyzer().analyze(CONCISE) == []


# --------------------------------------------------------------------- ruff


def test_ruff_findings_or_unavailable():
    analyzer = RuffAnalyzer()
    issues = analyzer.analyze("import os\n\ndef f(x):\n    y = 1\n    return x\n")
    if analyzer.last_status != "success":
        pytest.skip(f"ruff unavailable: {analyzer.last_error}")
    assert {"F401", "F841"} <= set(_codes(issues))
    assert all(issue.source == "ruff" for issue in issues)


# ----------------------------------------------------------------- analyzer


def test_analyzer_handles_syntax_error_and_size_limit():
    analyzer = CodeQualityAnalyzer(use_ruff=False)
    assert analyzer.analyze("def f(:\n").analysis_status == "syntax_error"
    assert analyzer.analyze("x = 1\n" * (MAX_SOURCE_BYTES // 6 + 10)).analysis_status == "too_large"
    assert analyzer.analyze("   ").analysis_status == "error"


def test_analyzer_full_report():
    report = CodeQualityAnalyzer().analyze(VERBOSE, "model_a")
    assert report.analysis_status == "success"
    assert report.candidate_id == "model_a"
    assert report.complexity.sloc == 6
    assert report.ast_metrics.loop_count == 1
    assert len(report.source_hash) == 64


# --------------------------------------------------------------- comparison


def test_compare_quality_verbosity_and_leaders():
    reports = CodeQualityAnalyzer(use_ruff=False).analyze_all(
        {"model_a": VERBOSE, "model_b": CONCISE, "model_c": LAMBDA}
    )
    comparison = compare_quality(reports)
    assert comparison.leaders["sloc"] == ["model_b", "model_c"]
    assert comparison.verbosity["model_a"].relative_verbosity_ratio == 3.0
    assert comparison.verbosity["model_a"].relative_line_reduction_pct == 66.7
    assert comparison.verbosity["model_b"].relative_verbosity_ratio == 1.0
    assert comparison.metrics["model_a"]["lint_issues"] is None  # ruff skipped


def test_verbosity_baseline_only_uses_eligible_candidates():
    reports = CodeQualityAnalyzer(use_ruff=False).analyze_all(
        {"model_a": VERBOSE, "model_c": LAMBDA, "broken": "def f(:"}
    )
    comparison = compare_quality(reports, eligible_ids=["model_a"], excluded_reasons={"model_c": "failures"})
    assert comparison.verbosity["model_a"].baseline_candidate == "model_a"
    assert comparison.verbosity["model_a"].relative_verbosity_ratio == 1.0
    assert comparison.verbosity["model_c"].eligible is False
    assert comparison.excluded_candidates == {"model_c": "failures", "broken": "analysis syntax_error"}


def test_eligible_from_adversarial_report():
    metrics = ReliabilityMetrics(
        candidates_evaluated=3, total_tests=1, baseline_tests=1, adaptive_tests=0,
        per_candidate={
            "a": CandidateReliability(),
            "b": CandidateReliability(suspected_failure_tests=2),
            "c": CandidateReliability(confirmed_failure_tests=1),
        },
    )
    report = AdversarialReport(
        specification_hash="h", candidate_ids=["a", "b", "c"],
        comparison_policy=ComparisonPolicy(), rounds_requested=0, tests_per_round=0,
        run=AdaptiveRunResult(records=[], failures=[]), metrics=metrics,
    )
    eligible, excluded = eligible_from_adversarial(report)
    assert eligible == ["a"] and set(excluded) == {"b", "c"}
    eligible, _ = eligible_from_adversarial(report, exclude_suspected=False)
    assert eligible == ["a", "b"]
