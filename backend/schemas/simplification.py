"""Pydantic schemas for Module 8: Verification-Guided Code Simplification."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class SimplificationOpportunity(BaseModel):
    """A structural finding (from Module 7) suggesting the code could be simpler."""

    category: str
    description: str
    line: int | None = None
    source: str


class RewriteCandidate(BaseModel):
    """A proposed simpler implementation of one original candidate."""

    rewrite_id: str
    original_candidate_id: str
    source_code: str
    strategy: Literal["ast", "llm"]
    explanation: str = ""
    transformations: list[str] = Field(default_factory=list)


class RegressionTest(BaseModel):
    """One input in the dynamically built regression suite."""

    test_id: str
    inputs: dict[str, Any]
    source: Literal[
        "user_example", "counterexample", "baseline", "adversarial", "holdout"
    ]
    # Holdout inputs are never shown to the rewriting LLM.
    holdout: bool = False


class RegressionFailure(BaseModel):
    """An input on which the rewrite behaves differently from the original."""

    test_id: str
    inputs: dict[str, Any]
    source: str = ""
    original_output: Any = None
    rewritten_output: Any = None
    reference_output: Any = None
    reason: str
    possible_repair: bool = False


class VerificationResult(BaseModel):
    """Regression and property evidence for one rewrite."""

    tests_run: int = 0
    tests_preserved: int = 0
    tests_inconclusive: int = 0
    holdout_tests_run: int = 0
    holdout_tests_preserved: int = 0
    failures: list[RegressionFailure] = Field(default_factory=list)
    property_checks_run: int = 0
    property_regressions: list[str] = Field(default_factory=list)
    property_checks_inconclusive: int = 0

    @property
    def preservation_rate(self) -> float | None:
        comparable = self.tests_run - self.tests_inconclusive
        return self.tests_preserved / comparable if comparable else None


class StructuralDelta(BaseModel):
    """Before/after structural metrics, kept separate (no weighted score)."""

    original_sloc: int
    rewritten_sloc: int
    original_ast_nodes: int
    rewritten_ast_nodes: int
    original_max_complexity: int
    rewritten_max_complexity: int
    sloc_reduction_pct: float
    ast_node_reduction_pct: float
    complexity_reduction_pct: float
    improved: bool
    reason: str = ""


class RewriteEvaluation(BaseModel):
    """Outcome for one rewrite. 'provisionally_accepted' is evidence, not proof."""

    rewrite: RewriteCandidate
    status: Literal["provisionally_accepted", "rejected", "inconclusive"]
    checks: dict[str, bool | None] = Field(default_factory=dict)
    reasons: list[str] = Field(default_factory=list)
    structure: StructuralDelta | None = None
    verification: VerificationResult | None = None


class SimplificationReport(BaseModel):
    """All simplification attempts for one original candidate."""

    candidate_id: str
    original_source: str
    opportunities: list[SimplificationOpportunity] = Field(default_factory=list)
    evaluations: list[RewriteEvaluation] = Field(default_factory=list)
    best_rewrite_id: str | None = None
    reliability_note: str = ""
    warnings: list[str] = Field(default_factory=list)

    def best(self) -> RewriteEvaluation | None:
        return next(
            (e for e in self.evaluations if e.rewrite.rewrite_id == self.best_rewrite_id),
            None,
        )


class SimplificationEvaluation(BaseModel):
    """Saved Module 8 artifact."""

    specification_hash: str
    comparison_mode: str
    regression_suite_size: int
    holdout_size: int
    generation_model: str | None = None
    reports: dict[str, SimplificationReport]
    limitations: list[str] = Field(default_factory=list)
