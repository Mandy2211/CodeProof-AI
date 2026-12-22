"""Structural comparison across candidates (metric leaders + verbosity), not a ranking."""

from backend.schemas.adversarial import AdversarialReport
from backend.schemas.quality import QualityComparison, QualityReport, VerbosityMetrics


# metric name -> True if lower is better
_METRIC_DIRECTION = {
    "sloc": True,
    "logical_loc": True,
    "ast_nodes": True,
    "max_cyclomatic_complexity": True,
    "average_cyclomatic_complexity": True,
    "max_control_nesting": True,
    "halstead_volume": True,
    "lint_issues": True,
    "redundancy_issues": True,
    "maintainability_index": False,
}


def eligible_from_adversarial(
    report: AdversarialReport,
    exclude_suspected: bool = True,
) -> tuple[list[str], dict[str, str]]:
    """Candidates whose functionality has no confirmed (and optionally suspected) failures.

    Verbosity is only meaningful between implementations of comparable functionality.
    """
    eligible: list[str] = []
    excluded: dict[str, str] = {}
    for candidate_id in report.candidate_ids:
        reliability = report.metrics.per_candidate.get(candidate_id)
        if reliability is None:
            excluded[candidate_id] = "not evaluated"
        elif reliability.confirmed_failure_tests:
            excluded[candidate_id] = f"{reliability.confirmed_failure_tests} confirmed failure test(s)"
        elif exclude_suspected and reliability.suspected_failure_tests:
            excluded[candidate_id] = f"{reliability.suspected_failure_tests} suspected failure test(s)"
        else:
            eligible.append(candidate_id)
    return eligible, excluded


def _metric_row(report: QualityReport) -> dict[str, float | int | None]:
    complexity, ast_metrics = report.complexity, report.ast_metrics
    return {
        "sloc": complexity.sloc,
        "logical_loc": complexity.logical_loc,
        "ast_nodes": ast_metrics.total_nodes,
        "max_cyclomatic_complexity": complexity.maximum_cyclomatic_complexity,
        "average_cyclomatic_complexity": complexity.average_cyclomatic_complexity,
        "max_control_nesting": ast_metrics.maximum_control_nesting,
        "halstead_volume": complexity.halstead_volume,
        "maintainability_index": complexity.maintainability_index,
        "lint_issues": len(report.lint_issues) if report.lint_status == "success" else None,
        "redundancy_issues": len(report.redundancy_issues),
    }


def compare_quality(
    reports: dict[str, QualityReport],
    eligible_ids: list[str] | None = None,
    excluded_reasons: dict[str, str] | None = None,
) -> QualityComparison:
    """Compare structural metrics.

    ``eligible_ids`` restricts the verbosity baseline to candidates with adequate
    verification evidence; when omitted every analysable candidate is eligible.
    """
    valid = {
        candidate_id: report
        for candidate_id, report in reports.items()
        if report.analysis_status == "success"
        and report.complexity is not None
        and report.ast_metrics is not None
    }
    excluded = dict(excluded_reasons or {})
    for candidate_id, report in reports.items():
        if candidate_id not in valid:
            excluded.setdefault(candidate_id, f"analysis {report.analysis_status}")

    metrics = {candidate_id: _metric_row(report) for candidate_id, report in valid.items()}

    leaders: dict[str, list[str]] = {}
    for metric, lower_is_better in _METRIC_DIRECTION.items():
        values = {cid: row[metric] for cid, row in metrics.items() if row[metric] is not None}
        if not values:
            continue
        best = min(values.values()) if lower_is_better else max(values.values())
        leaders[metric] = sorted(cid for cid, value in values.items() if value == best)

    eligible = [
        cid for cid in (eligible_ids if eligible_ids is not None else list(valid))
        if cid in valid
    ]
    notes = [
        "Metric leaders are not declarations of the best implementation.",
        "Verbosity compares SLOC only against eligible (functionally comparable) peers.",
    ]

    verbosity: dict[str, VerbosityMetrics] = {}
    eligible_sloc = {cid: metrics[cid]["sloc"] for cid in eligible if metrics[cid]["sloc"]}
    if eligible_sloc:
        baseline_id = min(eligible_sloc, key=lambda cid: (eligible_sloc[cid], cid))
        baseline = eligible_sloc[baseline_id]
        for cid, row in metrics.items():
            sloc = row["sloc"]
            if not sloc:
                continue
            verbosity[cid] = VerbosityMetrics(
                relative_verbosity_ratio=round(sloc / baseline, 3),
                relative_line_reduction_pct=round(max(0.0, (sloc - baseline) / sloc * 100), 1),
                baseline_candidate=baseline_id,
                baseline_sloc=baseline,
                eligible=cid in eligible,
            )
    else:
        notes.append("No eligible candidates: verbosity ratios were not computed.")

    return QualityComparison(
        metrics=metrics,
        leaders=leaders,
        verbosity=verbosity,
        eligible_candidates=eligible,
        excluded_candidates={cid: reason for cid, reason in excluded.items() if cid not in eligible},
        notes=notes,
    )
