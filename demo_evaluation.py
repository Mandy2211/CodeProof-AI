"""Combined Modules 6 + 7: reliability evidence alongside structural quality."""

import argparse

from backend.adversarial import save_adversarial_report
from backend.quality import eligible_from_adversarial, save_quality_report
from demo_adversarial import add_adversarial_arguments, print_adversarial_summary, run_adversarial
from demo_quality import evaluate_quality, print_quality_summary


def print_combined(report, evaluation) -> None:
    ids = report.candidate_ids
    width = max([12] + [len(cid) + 2 for cid in ids])
    rows = []
    for cid in ids:
        rel = report.metrics.per_candidate.get(cid)
        quality = evaluation.comparison.metrics.get(cid, {})
        verbosity = evaluation.comparison.verbosity.get(cid)
        rows.append({
            "Tests run": rel.tests_executed if rel else "n/a",
            "Confirmed fail": rel.confirmed_failure_tests if rel else "n/a",
            "Suspected fail": rel.suspected_failure_tests if rel else "n/a",
            "Inconclusive": rel.inconclusive_failure_tests if rel else "n/a",
            "SLOC": quality.get("sloc", "n/a"),
            "AST nodes": quality.get("ast_nodes", "n/a"),
            "Max CC": quality.get("max_cyclomatic_complexity", "n/a"),
            "Maintainab.": quality.get("maintainability_index", "n/a"),
            "Redundancy": quality.get("redundancy_issues", "n/a"),
            "Verbosity": f"{verbosity.relative_verbosity_ratio:.2f}x" if verbosity else "n/a",
        })

    print("\n" + "=" * 60)
    print("CODEPROOF AI - COMBINED EVALUATION (MODULES 6 + 7)")
    print("=" * 60)
    print("Metric".ljust(16) + "".join(cid.rjust(width) for cid in ids))
    for label in rows[0] if rows else []:
        print(label.ljust(16) + "".join(str(row[label]).rjust(width) for row in rows))
    print("\nShorter code only matters among candidates without failures; "
          "final ranking happens in Module 11.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI - combined reliability (M6) and structural (M7) evaluation"
    )
    add_adversarial_arguments(parser)
    parser.add_argument("--no-ruff", action="store_true")
    args = parser.parse_args()

    report, candidates = run_adversarial(args)
    adversarial_path = save_adversarial_report(report)

    eligible, excluded = eligible_from_adversarial(report)
    evaluation = evaluate_quality(candidates, eligible, excluded, use_ruff=not args.no_ruff)
    quality_path = save_quality_report(evaluation)

    print_adversarial_summary(report)
    print_quality_summary(evaluation)
    print_combined(report, evaluation)
    print("\nAdversarial report saved:", adversarial_path)
    print("Quality report saved:", quality_path)


if __name__ == "__main__":
    main()
