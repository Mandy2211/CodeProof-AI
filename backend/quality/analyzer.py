"""Module 7 engine: static structural quality analysis (no code execution)."""

import ast
import hashlib

from backend.quality.ast_analyzer import ASTAnalyzer
from backend.quality.complexity import ComplexityAnalyzer
from backend.quality.lint_analyzer import RuffAnalyzer
from backend.quality.redundancy import RedundancyAnalyzer
from backend.schemas.quality import QualityReport


MAX_SOURCE_BYTES = 200_000


class CodeQualityAnalyzer:
    """Combines AST, Radon, Ruff and custom redundancy analysis per implementation."""

    def __init__(
        self,
        ast_analyzer: ASTAnalyzer | None = None,
        complexity_analyzer: ComplexityAnalyzer | None = None,
        ruff_analyzer: RuffAnalyzer | None = None,
        redundancy_analyzer: RedundancyAnalyzer | None = None,
        use_ruff: bool = True,
    ):
        self.ast_analyzer = ast_analyzer or ASTAnalyzer()
        self.complexity_analyzer = complexity_analyzer or ComplexityAnalyzer()
        self.ruff_analyzer = ruff_analyzer or RuffAnalyzer()
        self.redundancy_analyzer = redundancy_analyzer or RedundancyAnalyzer()
        self.use_ruff = use_ruff

    def analyze(self, source_code: str, candidate_id: str = "candidate") -> QualityReport:
        source_hash = hashlib.sha256(source_code.encode("utf-8")).hexdigest()

        def failed(status: str, message: str) -> QualityReport:
            return QualityReport(
                candidate_id=candidate_id,
                source_hash=source_hash,
                analysis_status=status,
                error_message=message[:1000],
            )

        if len(source_code.encode("utf-8")) > MAX_SOURCE_BYTES:
            return failed("too_large", f"Source exceeds {MAX_SOURCE_BYTES} bytes")
        if not source_code.strip():
            return failed("error", "Empty source code")

        try:
            ast.parse(source_code)
        except SyntaxError as error:
            return failed("syntax_error", f"SyntaxError: {error}")
        except (ValueError, RecursionError, MemoryError) as error:
            return failed("error", f"{type(error).__name__}: {error}")

        report = QualityReport(
            candidate_id=candidate_id,
            source_hash=source_hash,
            analysis_status="success",
        )

        try:
            report.ast_metrics = self.ast_analyzer.analyze(source_code)
        except Exception as error:  # noqa: BLE001
            report.warnings.append(f"AST analysis failed: {type(error).__name__}: {error}")

        try:
            report.complexity = self.complexity_analyzer.analyze(source_code)
        except Exception as error:  # noqa: BLE001 - radon can choke on unusual tokens
            report.warnings.append(f"Radon analysis failed: {type(error).__name__}: {error}")

        try:
            report.redundancy_issues = self.redundancy_analyzer.analyze(source_code)
        except Exception as error:  # noqa: BLE001
            report.warnings.append(f"Redundancy analysis failed: {type(error).__name__}: {error}")

        if self.use_ruff:
            report.lint_issues = self.ruff_analyzer.analyze(source_code)
            report.lint_status = self.ruff_analyzer.last_status
            if self.ruff_analyzer.last_error:
                report.warnings.append(f"Ruff: {self.ruff_analyzer.last_error}")

        if report.ast_metrics is None or report.complexity is None:
            report.analysis_status = "error"
            report.error_message = "; ".join(report.warnings)[:1000]
        return report

    def analyze_all(self, candidates: dict[str, str]) -> dict[str, QualityReport]:
        return {
            candidate_id: self.analyze(source_code, candidate_id)
            for candidate_id, source_code in candidates.items()
        }
