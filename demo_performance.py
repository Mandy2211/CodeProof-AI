"""CLI demo for Module 9: Runtime & Memory Performance Analysis."""

import argparse
from pathlib import Path

from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.performance import PROFILING_CONFIG, Implementation, PerformanceEngine, save_performance_report
from backend.pipeline_io import (
    load_adversarial_report,
    load_candidates,
    load_json,
    load_oracle,
    load_specification,
    load_test_suite,
)
from backend.schemas.performance import PerformanceEvaluation
from backend.schemas.simplification import SimplificationEvaluation
from backend.simplification import accepted_rewrites


def print_performance_summary(evaluation: PerformanceEvaluation) -> None:
    print("\n" + "=" * 60)
    print("CODEPROOF AI - PERFORMANCE ANALYSIS (MODULE 9)")
    print("=" * 60)
    if evaluation.unsupported_reason:
        print("Performance analysis unavailable:", evaluation.unsupported_reason)
        return
    dimension = evaluation.dimension
    print(f"Scaled dimension: {dimension.parameter_path[0]} ({dimension.scaling_type}), "
          f"sizes {dimension.suggested_sizes} | {evaluation.repetitions} timed runs + "
          f"{evaluation.warmup} warm-up per workload")

    families = sorted({w.family for w in evaluation.workloads})
    for family in families:
        sizes = sorted({w.input_size for w in evaluation.workloads if w.family == family})
        print(f"\nFamily '{family}' - median runtime ms (peak Python memory KB)")
        print("Implementation".ljust(22) + "".join(f"n={s}".rjust(18) for s in sizes) + "   growth")
        for implementation_id, report in evaluation.reports.items():
            cells = []
            by_size = {m.input_size: m for m in report.measurements if m.family == family}
            for size in sizes:
                m = by_size.get(size)
                if m is None:
                    cells.append("-".rjust(18))
                elif m.status == "success":
                    flag = "!" if m.output_matches_reference is False else ""
                    cells.append(f"{m.median_runtime_ms:.3f} ({m.peak_python_memory_kb:.0f}){flag}".rjust(18))
                else:
                    cells.append(m.status[:17].rjust(18))
            estimate = report.complexity.get(family)
            growth = "n/a"
            if estimate and estimate.estimated_growth:
                growth = estimate.estimated_growth + ("?" if estimate.ambiguous else "")
                growth += f" (k={estimate.empirical_exponent})"
            elif estimate:
                growth = f"n/a: {estimate.reason}"
            label = implementation_id + ("" if report.eligible or report.kind == "reference" else " *")
            print(label[:21].ljust(22) + "".join(cells) + "   " + growth)
    print("(! = output differs from reference; ? = ambiguous fit; k = log-log slope; "
          "* = not eligible as performance winner)")

    for implementation_id, report in evaluation.reports.items():
        if report.ineligibility_reasons and report.kind != "reference":
            print(f"  {implementation_id} not eligible: {'; '.join(report.ineligibility_reasons)}")

    for comparison in evaluation.rewrite_comparisons:
        if comparison.median_speedup is None and comparison.below_resolution:
            print(f"\n{comparison.other_id} vs {comparison.baseline_id}: speedup not measurable "
                  f"({comparison.below_resolution} workload(s) below timing resolution), "
                  f"median memory reduction {comparison.median_memory_reduction_pct}%")
        else:
            print(f"\n{comparison.other_id} vs {comparison.baseline_id}: median speedup "
                  f"{comparison.median_speedup}x, at largest size {comparison.largest_size_speedup}x, "
                  f"median memory reduction {comparison.median_memory_reduction_pct}%")
        for regression in comparison.regressions:
            print(f"  regression: {regression}")

    for key, ranking in evaluation.fastest_at_largest_size.items():
        print(f"\nFastest eligible at {key}: {' < '.join(ranking)}")
    for note in evaluation.notes:
        print("\nNOTE:", note)
    for note in evaluation.limitations:
        print("NOTE:", note)


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeProof AI Module 9 - Performance & Memory Analysis")
    parser.add_argument("--spec-file", type=Path, required=True)
    parser.add_argument("--oracle-file", type=Path, required=True)
    parser.add_argument("--suite-file", type=Path, required=True)
    parser.add_argument("--implementations-file", type=Path)
    parser.add_argument("--candidate", action="append", default=[], metavar="ID=FILE.py")
    parser.add_argument("--simplification-report", type=Path, help="Module 8 report: profile accepted rewrites too")
    parser.add_argument("--adversarial-report", type=Path, help="Module 6 report: failing candidates are not eligible")
    parser.add_argument("--parameter", type=str, help="Parameter to scale (default: auto)")
    parser.add_argument("--sizes", type=str, help="Comma-separated sizes, e.g. 100,300,1000,3000,10000")
    parser.add_argument("--families", type=str, help="Comma-separated workload families to keep")
    parser.add_argument("--repetitions", type=int, default=7)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=PROFILING_CONFIG.timeout_seconds,
                        help="Per-workload profiling time limit (s)")
    parser.add_argument("--no-reference", action="store_true", help="Skip profiling the reference")
    args = parser.parse_args()

    specification = load_specification(args.spec_file)
    implementations = {
        cid: Implementation(code)
        for cid, code in load_candidates(args.implementations_file, args.candidate, specification).items()
    }
    if args.simplification_report:
        simplification = SimplificationEvaluation.model_validate(load_json(args.simplification_report))
        for rewrite_id, (parent, code) in accepted_rewrites(simplification).items():
            implementations[rewrite_id] = Implementation(code, "rewrite", parent)
    if not implementations:
        raise SystemExit("Provide --implementations-file, --candidate and/or --simplification-report")

    sandbox = DockerSandbox(config=PROFILING_CONFIG.model_copy(update={"timeout_seconds": args.timeout}))
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    engine = PerformanceEngine(sandbox=sandbox, repetitions=args.repetitions, warmup=args.warmup)
    evaluation = engine.evaluate(
        specification=specification,
        oracle=load_oracle(args.oracle_file),
        test_suite=load_test_suite(args.suite_file),
        implementations=implementations,
        parameter=args.parameter,
        sizes=[int(s) for s in args.sizes.split(",")] if args.sizes else None,
        families=args.families.split(",") if args.families else None,
        adversarial_report=load_adversarial_report(args.adversarial_report) if args.adversarial_report else None,
        include_reference=not args.no_reference,
    )
    path = save_performance_report(evaluation)
    print_performance_summary(evaluation)
    print("\nPerformance report saved:", path)


if __name__ == "__main__":
    main()
