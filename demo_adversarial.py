"""CLI demo for Module 6: Differential & Adaptive Adversarial Testing."""

import argparse
import json
from pathlib import Path

from backend.adversarial import AdaptiveTestingEngine, save_adversarial_report
from backend.adversarial.targeted_generator import TargetedGenerator
from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.pipeline_io import (
    load_candidates,
    load_evidence,
    load_execution_report,
    load_oracle,
    load_specification,
    load_test_suite,
)
from backend.schemas.adversarial import AdversarialReport, ComparisonPolicy
from backend.schemas.execution import ExecutionConfig


def add_adversarial_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--spec-file", type=Path, required=True, help="Module 1 specification JSON")
    parser.add_argument("--oracle-file", type=Path, required=True, help="Module 3 reviewed oracle JSON")
    parser.add_argument("--suite-file", type=Path, required=True, help="Module 4 test suite JSON")
    parser.add_argument("--execution-file", type=Path, required=True, help="Module 5 execution report JSON")
    parser.add_argument("--implementations-file", type=Path, help="Module 2 ImplementationBatch JSON")
    parser.add_argument("--candidate", action="append", default=[], metavar="ID=FILE.py",
                        help="Candidate from a Python file (repeatable); IDs must match the execution report")
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--tests-per-round", type=int, default=10)
    parser.add_argument("--minimize", type=int, default=3, help="Failures to minimize")
    parser.add_argument("--minimize-attempts", type=int, default=15)
    parser.add_argument("--no-llm", action="store_true", help="Deterministic mutations only (no API calls)")
    parser.add_argument("--model", type=str, default=None, help="Override TEST_MODEL for adversarial generation")
    parser.add_argument("--comparison", choices=["auto", "exact", "unordered", "numeric_tolerance"],
                        default="auto", help="Output comparison policy (auto: from return type)")
    parser.add_argument("--no-mutation-required", action="store_true",
                        help="The specification forbids modifying inputs")
    parser.add_argument("--evidence-file", type=Path, help="JSON {test_id: TestEvidence} overrides")
    parser.add_argument("--timeout", type=float, default=3.0, help="Per-call sandbox timeout (s)")
    parser.add_argument("--seed", type=int, default=42)


def run_adversarial(args: argparse.Namespace):
    specification = load_specification(args.spec_file)
    oracle = load_oracle(args.oracle_file)
    test_suite = load_test_suite(args.suite_file)
    execution_report = load_execution_report(args.execution_file)
    candidates = load_candidates(args.implementations_file, args.candidate, specification)
    if not candidates:
        raise SystemExit("Provide --implementations-file and/or --candidate ID=file.py")

    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=args.timeout))
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    policy = None if args.comparison == "auto" else ComparisonPolicy(
        mode=args.comparison, reason="Selected on the command line"
    )
    engine = AdaptiveTestingEngine(
        sandbox=sandbox,
        generator=None if args.no_llm else TargetedGenerator(model=args.model),
        policy=policy,
        use_llm=not args.no_llm,
        seed=args.seed,
    )
    report = engine.evaluate(
        specification=specification,
        candidates=candidates,
        oracle=oracle,
        test_suite=test_suite,
        baseline_report=execution_report,
        evidence_by_test=load_evidence(args.evidence_file) if args.evidence_file else None,
        rounds=args.rounds,
        tests_per_round=args.tests_per_round,
        max_minimizations=args.minimize,
        minimization_attempts=args.minimize_attempts,
        no_mutation_required=args.no_mutation_required,
    )
    return report, candidates


def _fmt_rate(value: float | None) -> str:
    return "n/a (no verified evidence)" if value is None else f"{value:.1%}"


def print_adversarial_summary(report: AdversarialReport, max_failures: int = 10) -> None:
    run, metrics = report.run, report.metrics
    print("\n" + "=" * 60)
    print("CODEPROOF AI - RELIABILITY ANALYSIS (MODULE 6)")
    print("=" * 60)
    print(f"Comparison policy: {report.comparison_policy.mode} ({report.comparison_policy.reason})")
    print(f"Tests: {metrics.total_tests} ({metrics.baseline_tests} baseline + "
          f"{metrics.adaptive_tests} adaptive) | rounds {run.rounds_completed}/{report.rounds_requested}")
    print(f"Adaptive inputs: {run.llm_inputs_accepted} from LLM ({run.llm_calls} call(s)), "
          f"{run.mutation_inputs_accepted} from mutation, {run.inputs_rejected} rejected")
    print(f"Disagreement rate between candidates: {_fmt_rate(metrics.disagreement_rate)}")
    print(f"Failure discovery rate (confirmed): {_fmt_rate(metrics.failure_discovery_rate)}")
    if metrics.mean_counterexample_reduction is not None:
        print(f"Mean counterexample reduction: {metrics.mean_counterexample_reduction:.1f}%")
    if metrics.reference_failures:
        print(f"WARNING: the reference itself failed {metrics.reference_failures} verified example(s)")

    print("\nPer candidate:")
    for candidate_id, rel in metrics.per_candidate.items():
        print(f"  {candidate_id}: confirmed {rel.confirmed_failure_tests}, suspected "
              f"{rel.suspected_failure_tests}, inconclusive {rel.inconclusive_failure_tests} "
              f"(of {rel.tests_executed} tests) | verified tests {rel.verified_tests} | "
              f"confirmed break rate {_fmt_rate(rel.confirmed_break_rate)}")
        if rel.failure_types:
            print(f"      failure types: {rel.failure_types}")

    order = {"confirmed": 0, "suspected": 1, "inconclusive": 2}
    shown = sorted(
        run.failures,
        key=lambda f: (f.minimized_input is None, order[f.confidence]),
    )[:max_failures]
    if shown:
        print(f"\nFailure evidence (showing {len(shown)} of {len(run.failures)}):")
    for failure in shown:
        print(f"  [{failure.confidence}] {failure.candidate_id} {failure.failure_type} "
              f"on {failure.test_id}{' (' + failure.property_id + ')' if failure.property_id else ''}")
        print(f"      input:    {json.dumps(failure.original_input, default=repr)[:150]}")
        print(f"      expected: {json.dumps(failure.expected, default=repr)[:100]} | "
              f"actual: {json.dumps(failure.actual, default=repr)[:100]}")
        if failure.reproduced is not None:
            print(f"      reproduced: {failure.reproduced}")
        if failure.minimized_input is not None:
            print(f"      minimized: {json.dumps(failure.minimized_input, default=repr)[:150]} "
                  f"(confidence {failure.minimized_confidence})")
    if not run.failures:
        print("\nNo behavioural differences observed.")

    for warning in run.warnings:
        print("WARNING:", warning)
    print("\nDisagreements are evidence; only 'confirmed' failures rest on independent verification.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="CodeProof AI Module 6 - Differential & Adaptive Adversarial Testing"
    )
    add_adversarial_arguments(parser)
    args = parser.parse_args()
    report, _ = run_adversarial(args)
    path = save_adversarial_report(report)
    print_adversarial_summary(report)
    print("\nAdversarial report saved:", path)


if __name__ == "__main__":
    main()
