"""Pydantic schemas for Module 7: AST & Structural Complexity Analysis."""

from typing import Literal

from pydantic import BaseModel, Field


class ASTMetrics(BaseModel):
    """Structural counts taken from the Python AST."""

    total_nodes: int
    function_count: int
    class_count: int
    loop_count: int
    branch_count: int
    comprehension_count: int
    exception_handler_count: int
    lambda_count: int
    return_count: int
    import_count: int
    maximum_ast_depth: int
    maximum_control_nesting: int


class ComplexityMetrics(BaseModel):
    """Size, complexity and maintainability metrics (Radon)."""

    loc: int
    sloc: int
    logical_loc: int
    comment_lines: int
    docstring_lines: int
    blank_lines: int
    average_cyclomatic_complexity: float
    maximum_cyclomatic_complexity: int
    complexity_rank: str
    maintainability_index: float
    halstead_volume: float
    halstead_difficulty: float
    halstead_effort: float
    function_complexities: dict[str, int] = Field(default_factory=dict)


class QualityIssue(BaseModel):
    """One static-analysis finding (Ruff or custom redundancy analysis)."""

    source: Literal["ruff", "redundancy"]
    code: str
    message: str
    line: int | None = None
    column: int | None = None
    fixable: bool = False


class QualityReport(BaseModel):
    """Static structural quality report for one implementation. Code is never executed."""

    candidate_id: str
    source_hash: str
    analysis_status: Literal["success", "syntax_error", "too_large", "error"]
    error_message: str | None = None
    ast_metrics: ASTMetrics | None = None
    complexity: ComplexityMetrics | None = None
    lint_status: Literal["success", "unavailable", "error", "skipped"] = "skipped"
    lint_issues: list[QualityIssue] = Field(default_factory=list)
    redundancy_issues: list[QualityIssue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class VerbosityMetrics(BaseModel):
    """Relative Code Verbosity Ratio and line-reduction opportunity vs the shortest peer."""

    relative_verbosity_ratio: float
    relative_line_reduction_pct: float
    baseline_candidate: str
    baseline_sloc: int
    eligible: bool


class QualityComparison(BaseModel):
    """Structural comparison across candidates. Not a ranking (that is Module 11)."""

    metrics: dict[str, dict[str, float | int | None]]
    leaders: dict[str, list[str]]
    verbosity: dict[str, VerbosityMetrics] = Field(default_factory=dict)
    eligible_candidates: list[str] = Field(default_factory=list)
    excluded_candidates: dict[str, str] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


class QualityEvaluation(BaseModel):
    """Saved Module 7 artifact."""

    reports: dict[str, QualityReport]
    comparison: QualityComparison
