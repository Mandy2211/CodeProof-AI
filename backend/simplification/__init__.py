"""Module 8: Verification-Guided Code Simplification."""

import uuid
from pathlib import Path

from backend.schemas.simplification import SimplificationEvaluation
from backend.simplification.ast_transformer import ASTSimplifier
from backend.simplification.comparator import percentage_reduction, structural_delta
from backend.simplification.engine import SimplificationEngine
from backend.simplification.generator import SimplificationGenerator
from backend.simplification.opportunity_detector import OpportunityDetector
from backend.simplification.regression_suite import build_regression_suite
from backend.simplification.validator import RewriteValidator
from backend.simplification.verifier import RegressionVerifier


def save_simplification_report(
    evaluation: SimplificationEvaluation,
    output_dir: Path = Path("artifacts/simplification_reports"),
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(evaluation.model_dump_json(indent=2), encoding="utf-8")
    return path


def accepted_rewrites(evaluation: SimplificationEvaluation) -> dict[str, tuple[str, str]]:
    """{rewrite_id: (original_candidate_id, source_code)} for each candidate's best rewrite."""
    result = {}
    for candidate_id, report in evaluation.reports.items():
        best = report.best()
        if best is not None:
            result[best.rewrite.rewrite_id] = (candidate_id, best.rewrite.source_code)
    return result


__all__ = [
    "ASTSimplifier",
    "OpportunityDetector",
    "RegressionVerifier",
    "RewriteValidator",
    "SimplificationEngine",
    "SimplificationGenerator",
    "accepted_rewrites",
    "build_regression_suite",
    "percentage_reduction",
    "save_simplification_report",
    "structural_delta",
]
