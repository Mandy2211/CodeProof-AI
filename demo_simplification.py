"""CLI demo for Module 8: Verification-Guided Code Simplification."""

import argparse
from pathlib import Path

from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.pipeline_io import (
    load_adversarial_report,
    load_candidates,
    load_execution_report,
    load_oracle,
    load_specification,
    load_test_suite,
)
from backend.schemas.adversarial import ComparisonPolicy
from backend.schemas.execution import ExecutionConfig
from backend.schemas.simplification import SimplificationEvaluation
from backend.simplification import SimplificationEngine, SimplificationGenerator, save_simplification_report


def print_simplification_summary(evaluation: SimplificationEvaluation, show_code: bool = True) -> None:
    print("\n" + "=" * 60)
    print("CODEPROOF AI - VERIFICATION-GUIDED SIMPLIFICATION (MODULE 8)")
    print("=" * 60)
    print(f"Regression suite: {evaluation.regression_suite_size} inputs "
          f"({evaluation.holdout_size} holdout, never shown to the rewriting LLM) | "
          f"comparison: {evaluation.comparison_mode}")

    for candidate_id, report in evaluation.reports.items():
        print(f"\n{candidate_id}: {len(report.opportunities)} opportunity(ies) from Module 7")
        for opportunity in report.opportunities[:6]:
            print(f"  - [{opportunity.category}] {opportunity.description}"
                  + (f" (line {opportunity.line})" if opportunity.line else ""))
        if report.reliability_note:
            print(f"  note: {report.reliability_note}")
        for warning in report.warnings:
            print(f"  warning: {warning}")

        for evaluation_item in report.evaluations:
            rewrite = evaluation_item.rewrite
            print(f"\n  {rewrite.rewrite_id} [{rewrite.strategy}] -> {evaluation_item.status.upper()}")
            structure = evaluation_item.structure
            if structure:
                print(f"    SLOC {structure.original_sloc} -> {structure.rewritten_sloc} "
                      f"({structure.sloc_reduction_pct:+.1f}% reduction) | AST nodes "
                      f"{structure.original_ast_nodes} -> {structure.rewritten_ast_nodes} | max CC "
                      f"{structure.original_max_complexity} -> {structure.rewritten_max_complexity}")
            verification = evaluation_item.verification
            if verification:
                print(f"    regression: {verification.tests_preserved}/{verification.tests_run} preserved "
                      f"({verification.tests_inconclusive} inconclusive; holdout "
                      f"{verification.holdout_tests_preserved}/{verification.holdout_tests_run}) | "
                      f"property checks {verification.property_checks_run - len(verification.property_regressions)}"
                      f"/{verification.property_checks_run}")
            for transformation in rewrite.transformations:
                print(f"    - {transformation}")
            for reason in evaluation_item.reasons[:5]:
                print(f"    reason: {reason}")

        best = report.best()
        if best and show_code:
            print(f"\n  Best accepted rewrite ({best.rewrite.rewrite_id}):")
            print("    " + best.rewrite.source_code.strip().replace("\n", "\n    "))

    print("\nPerformance and security of accepted rewrites are pending (Modules 9 and 10).")


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeProof AI Module 8 - Verification-Guided Simplification")
    parser.add_argument("--spec-file", type=Path, required=True)
    parser.add_argument("--oracle-file", type=Path, required=True)
    parser.add_argument("--suite-file", type=Path, required=True)
    parser.add_argument("--execution-file", type=Path, required=True, help="Module 5 execution report")
    parser.add_argument("--adversarial-report", type=Path, help="Module 6 report (counterexamples, adaptive inputs)")
    parser.add_argument("--implementations-file", type=Path)
    parser.add_argument("--candidate", action="append", default=[], metavar="ID=FILE.py")
    parser.add_argument("--no-llm", action="store_true", help="Only deterministic AST rewrites (no API calls)")
    parser.add_argument("--model", type=str, default=None)
    parser.add_argument("--max-regression-tests", type=int, default=40)
    parser.add_argument("--holdout", type=int, default=10)
    parser.add_argument("--comparison", choices=["auto", "exact", "unordered", "numeric_tolerance"], default="auto")
    parser.add_argument("--timeout", type=float, default=3.0)
    args = parser.parse_args()

    specification = load_specification(args.spec_file)
    candidates = load_candidates(args.implementations_file, args.candidate, specification)
    if not candidates:
        raise SystemExit("Provide --implementations-file and/or --candidate ID=file.py")

    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=args.timeout))
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    engine = SimplificationEngine(
        sandbox=sandbox,
        generator=None if args.no_llm else SimplificationGenerator(model=args.model),
        use_llm=not args.no_llm,
        policy=None if args.comparison == "auto" else ComparisonPolicy(mode=args.comparison),
    )
    evaluation = engine.evaluate(
        specification=specification,
        oracle=load_oracle(args.oracle_file),
        test_suite=load_test_suite(args.suite_file),
        candidates=candidates,
        execution_report=load_execution_report(args.execution_file),
        adversarial_report=load_adversarial_report(args.adversarial_report) if args.adversarial_report else None,
        max_regression_tests=args.max_regression_tests,
        holdout_count=args.holdout,
    )
    path = save_simplification_report(evaluation)
    print_simplification_summary(evaluation)
    print("\nSimplification report saved:", path)


if __name__ == "__main__":
    main()
