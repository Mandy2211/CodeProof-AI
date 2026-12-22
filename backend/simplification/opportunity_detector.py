"""Turns Module 7 quality reports into simplification opportunities (no re-analysis)."""

from backend.schemas.quality import QualityReport
from backend.schemas.simplification import SimplificationOpportunity


# Ruff rule prefixes that indicate removable or simplifiable code.
_RUFF_PREFIXES = ("SIM", "C4", "RET", "F841", "F401", "F811")
# Initial heuristics, not universal definitions of "too complex".
COMPLEXITY_THRESHOLD = 10
NESTING_THRESHOLD = 3


class OpportunityDetector:
    def detect(self, quality_report: QualityReport) -> list[SimplificationOpportunity]:
        opportunities = [
            SimplificationOpportunity(
                category=issue.code,
                description=issue.message,
                line=issue.line,
                source=issue.source,
            )
            for issue in quality_report.redundancy_issues + quality_report.lint_issues
            if issue.source == "redundancy" or issue.code.startswith(_RUFF_PREFIXES)
        ]

        metrics = quality_report.complexity
        if metrics is not None and metrics.maximum_cyclomatic_complexity > COMPLEXITY_THRESHOLD:
            opportunities.append(SimplificationOpportunity(
                category="high_complexity",
                description=(
                    f"Maximum cyclomatic complexity {metrics.maximum_cyclomatic_complexity} "
                    f"exceeds {COMPLEXITY_THRESHOLD}; consider simplifying control flow"
                ),
                source="radon",
            ))

        ast_metrics = quality_report.ast_metrics
        if ast_metrics is not None and ast_metrics.maximum_control_nesting > NESTING_THRESHOLD:
            opportunities.append(SimplificationOpportunity(
                category="deep_nesting",
                description=(
                    f"Control structures nested {ast_metrics.maximum_control_nesting} deep"
                ),
                source="ast",
            ))
        return opportunities
