"""Module 7: AST & Structural Complexity Analysis."""

import uuid
from pathlib import Path

from backend.quality.analyzer import CodeQualityAnalyzer
from backend.quality.ast_analyzer import ASTAnalyzer
from backend.quality.comparison import compare_quality, eligible_from_adversarial
from backend.quality.complexity import ComplexityAnalyzer
from backend.quality.lint_analyzer import RuffAnalyzer
from backend.quality.redundancy import RedundancyAnalyzer
from backend.schemas.quality import QualityEvaluation


def save_quality_report(
    evaluation: QualityEvaluation,
    output_dir: Path = Path("artifacts/quality_reports"),
) -> Path:
    """Persist a QualityEvaluation as JSON and return its path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(evaluation.model_dump_json(indent=2), encoding="utf-8")
    return path


__all__ = [
    "ASTAnalyzer",
    "CodeQualityAnalyzer",
    "ComplexityAnalyzer",
    "RedundancyAnalyzer",
    "RuffAnalyzer",
    "compare_quality",
    "eligible_from_adversarial",
    "save_quality_report",
]
