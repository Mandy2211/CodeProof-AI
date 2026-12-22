"""CodeProof AI - full pipeline (Modules 1-11) from a requirement or saved artifacts."""

import argparse
import json

from backend.execution.sandbox import SandboxUnavailableError
from backend.pipeline import PipelineContext, PipelineOptions, run_pipeline
from backend.schemas.evidence import FinalReport
from backend.schemas.ranking import DEFAULT_WEIGHTS, RankingConfig

_STATUS = {"eligible": "ELIGIBLE", "rejected": "REJECTED", "review_required": "REVIEW",
           "insufficient_evidence": "INSUFFICIENT"}


def _fmt(value, digits=3):
    if value is None:
        return "-"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def print_final_summary(report: FinalReport) -> None:
    ranking, summary = report.ranking, report.summary
    print("\n" + "=" * 72)
    print("CODEPROOF AI - RANKING & EVIDENCE (MODULE 11)")
    print("=" * 72)
    print(f"Implementations {summary['implementations']} | eligible {summary['eligible']} | rejected "
          f"{summary['rejected']} | held {summary['held']} | test inputs {summary['test_inputs']} | "
          f"distinct failures {summary['distinct_failure_cases']} | security violations {summary['security_violations']}")
    print(f"\n{'Candidate':<18}{'type':<9}{'verified':>9}{'conf.f':>7}{'SLOC':>6}{'CC':>4}"
          f"{'runtime ms':>12}{'mem KB':>9}  {'security':<22}status")
    for cid, m in ranking.candidates.items():
        print(f"{cid:<18}{m.candidate_type:<9}{m.verified_tests:>9}{m.confirmed_functional_failures:>7}"
              f"{_fmt(m.sloc):>6}{_fmt(m.cyclomatic_complexity):>4}{_fmt(m.median_runtime_ms):>12}"
              f"{_fmt(m.peak_memory_kb, 1):>9}  {m.security_status:<22}{_STATUS[ranking.decisions[cid].status]}")
    for cid, decision in ranking.decisions.items():
        for reason in decision.reasons:
            print(f"  {cid}: {reason}")
    if ranking.ranked:
        print("\nRanking (Pareto-optimal first):")
        for row in ranking.ranked:
            star = "*" if row.pareto_optimal else " "
            dominated = f"  dominated by {', '.join(row.dominated_by)}" if row.dominated_by else ""
            print(f"  {row.rank}. {star} {row.candidate_id:<18} score {row.score:6.1f}{dominated}")
    rec = ranking.recommendation
    print("\n" + rec.headline)
    for line in rec.reasons + rec.trade_offs:
        print("  -", line)
    metrics = report.research_metrics.model_dump()
    print("\nResearch metrics:", json.dumps({k: v for k, v in metrics.items() if v is not None}))
    for warning in summary.get("warnings", []):
        print("WARNING:", warning)
    for note in ranking.notes:
        print("NOTE:", note)


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeProof AI - full evaluation pipeline (Modules 1-11)")
    parser.add_argument("--requirement", type=str, help="Natural-language requirement (uses LLMs for M1-M4)")
    parser.add_argument("--spec-file")
    parser.add_argument("--implementations-file")
    parser.add_argument("--oracle-file")
    parser.add_argument("--suite-file")
    parser.add_argument("--execution-file")
    parser.add_argument("--no-llm", action="store_true",
                        help="No LLM calls in Modules 6, 8 and 10 (M1-M4 still need artifacts or an LLM)")
    parser.add_argument("--no-performance", action="store_true")
    parser.add_argument("--min-verified-tests", type=int, default=10)
    parser.add_argument("--weights", type=str, help=f"JSON weights, keys {list(DEFAULT_WEIGHTS)}")
    args = parser.parse_args()

    config = RankingConfig(minimum_verified_tests=args.min_verified_tests,
                           require_performance=not args.no_performance)
    if args.weights:
        config.weights = json.loads(args.weights)
    options = PipelineOptions(
        requirement=args.requirement, spec_file=args.spec_file, implementations_file=args.implementations_file,
        oracle_file=args.oracle_file, suite_file=args.suite_file, execution_file=args.execution_file,
        use_llm_adversarial=not args.no_llm, use_llm_simplification=not args.no_llm,
        use_llm_security=not args.no_llm, run_performance=not args.no_performance, ranking=config,
    )
    try:
        report, directory = run_pipeline(options, PipelineContext(on_log=lambda m: print(m, flush=True)))
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))
    print_final_summary(report)
    print(f"\nEvaluation saved: {directory}")


if __name__ == "__main__":
    main()
