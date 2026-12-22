"""CLI demo for Module 7: AST & Structural Complexity Analysis (no code is executed)."""

import argparse
from pathlib import Path

from backend.pipeline_io import load_adversarial_report, load_candidates, load_specification
from backend.quality import (
    CodeQualityAnalyzer,
    compare_quality,
    eligible_from_adversarial,
    save_quality_report,
)
from backend.schemas.quality import QualityEvaluation


EXAMPLE_CANDIDATES = {
    "model_a": (
        "def count_positive(numbers):\n"
        "    count = 0\n"
        "    for number in numbers:\n"
        "        if number > 0:\n"
        "            count = count + 1\n"
        "    return count\n"
    ),
    "model_b": "def count_positive(numbers):\n    return sum(1 for n in numbers if n > 0)\n",
    "model_c": "def count_positive(numbers):\n    return len(list(filter(lambda x:x>0,numbers)))\n",
}

_COLUMNS = [
    ("sloc", "SLOC"),
    ("logical_loc", "LLOC"),
    ("ast_nodes", "AST nodes"),
    ("max_cyclomatic_complexity", "Max CC"),
    ("max_control_nesting", "Nesting"),
    ("maintainability_index", "MI"),
    ("halstead_volume", "Halstead V"),
    ("lint_issues", "Ruff"),
    ("redundancy_issues", "Redundancy"),
]


def evaluate_quality(
    candidates: dict[str, str],
    eligible: list[str] | None = None,
    excluded: dict[str, str] | None = None,
    use_ruff: bool = True,
) -> QualityEvaluation:
    reports = CodeQualityAnalyzer(use_ruff=use_ruff).analyze_all(candidates)
    return QualityEvaluation(
        reports=reports,
        comparison=compare_quality(reports, eligible, excluded),
    )


def print_quality_summary(evaluation: QualityEvaluation) -> None:
    comparison = evaluation.comparison
    print("\n" + "=" * 60)
    print("CODEPROOF AI - STRUCTURAL QUALITY (MODULE 7)")
    print("=" * 60)

    ids = list(comparison.metrics)
    width = max([len("Metric")] + [len(cid) for cid in ids]) + 2
    print("Metric".ljust(14) + "".join(cid.rjust(width) for cid in ids))
    for key, label in _COLUMNS:
        values = []
        for cid in ids:
            value = comparison.metrics[cid][key]
            text = "n/a" if value is None else (f"{value:.1f}" if isinstance(value, float) else str(value))
            if cid in comparison.leaders.get(key, []):
                text += "*"
            values.append(text.rjust(width))
        print(label.ljust(14) + "".join(values))
    print("(* = metric leader; leaders are not a ranking)")

    if comparison.verbosity:
        print("\nRelative code verbosity (vs shortest eligible peer):")
        for cid, verbosity in comparison.verbosity.items():
            flag = "" if verbosity.eligible else "  [not functionally verified]"
            print(f"  {cid}: {verbosity.relative_verbosity_ratio:.2f}x, potential line reduction "
                  f"{verbosity.relative_line_reduction_pct:.1f}% (baseline {verbosity.baseline_candidate}, "
                  f"{verbosity.baseline_sloc} SLOC){flag}")
    for cid, reason in comparison.excluded_candidates.items():
        print(f"  excluded from verbosity baseline: {cid} ({reason})")

    for cid, report in evaluation.reports.items():
        issues = report.redundancy_issues + report.lint_issues
        if report.analysis_status != "success":
            print(f"\n{cid}: analysis {report.analysis_status} - {report.error_message}")
            continue
        if issues:
            print(f"\n{cid} findings:")
            for issue in issues[:12]:
                print(f"  line {issue.line}: [{issue.code}] {issue.message}")
        if report.lint_status not in ("success", "skipped"):
            print(f"  (ruff {report.lint_status})")
    for note in comparison.notes:
        print("NOTE:", note)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 7 - AST & Structural Complexity Analysis"
    )
    parser.add_argument("--implementations-file", type=Path, help="Module 2 ImplementationBatch JSON")
    parser.add_argument("--candidate", action="append", default=[], metavar="ID=FILE.py")
    parser.add_argument("--spec-file", type=Path, help="Optional: check the batch matches this spec")
    parser.add_argument("--adversarial-report", type=Path,
                        help="Module 6 report: only failure-free candidates form the verbosity baseline")
    parser.add_argument("--no-ruff", action="store_true")
    args = parser.parse_args()

    specification = load_specification(args.spec_file) if args.spec_file else None
    candidates = load_candidates(args.implementations_file, args.candidate, specification)
    if not candidates:
        print("No candidates given: analysing the built-in count_positive examples.")
        candidates = EXAMPLE_CANDIDATES

    eligible = excluded = None
    if args.adversarial_report:
        eligible, excluded = eligible_from_adversarial(
            load_adversarial_report(args.adversarial_report)
        )

    evaluation = evaluate_quality(candidates, eligible, excluded, use_ruff=not args.no_ruff)
    path = save_quality_report(evaluation)
    print_quality_summary(evaluation)
    print("\nQuality report saved:", path)


if __name__ == "__main__":
    main()
