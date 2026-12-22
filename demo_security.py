"""CLI demo for Module 10: Security Verification."""

import argparse
import json
from pathlib import Path

from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
from backend.performance.engine import Implementation
from backend.pipeline_io import (
    load_adversarial_report,
    load_candidates,
    load_json,
    load_oracle,
    load_specification,
    load_test_suite,
)
from backend.schemas.security import SecurityEvaluation
from backend.schemas.simplification import SimplificationEvaluation
from backend.security import save_security_report
from backend.security.engine import SecurityEngine, SecurityPolicy
from backend.security.test_generator import SecurityTestGenerator
from backend.security.threat_model import ThreatModelGenerator
from backend.simplification import accepted_rewrites

_LABEL = {"passed_scoped_checks": "PASSED (scoped)", "review_required": "REVIEW", "inconclusive": "INCONCLUSIVE",
          "failed": "FAILED"}


def print_security_summary(evaluation: SecurityEvaluation) -> None:
    model = evaluation.threat_model
    print("\n" + "=" * 60)
    print("CODEPROOF AI - SECURITY VERIFICATION (MODULE 10)")
    print("=" * 60)
    print(f"Threat model ({model.source}{', ' + model.generation_model if model.generation_model else ''}): "
          f"task type {model.task_type}")
    for prop in model.security_properties:
        print(f"  {prop.property_id} [{prop.origin.split('_')[0]}, {prop.verification_method}, {prop.severity}] "
              f"{prop.description}")
    for warning in model.warnings + evaluation.security_tests.warnings:
        print("  warning:", warning)
    tests = evaluation.security_tests.tests
    counts = {s: sum(t.expectation_status == s for t in tests) for s in ("independently_validated", "corroborated", "unresolved")}
    print(f"Security tests: {len(tests)} ({counts['independently_validated']} independently validated, "
          f"{counts['corroborated']} corroborated, {counts['unresolved']} unresolved)")

    print(f"\n{'Implementation':<24}{'tests p/f/i/u':>16}{'findings':>12}  decision")
    for cid, report in evaluation.reports.items():
        active = [f for f in report.findings if f.status != "dismissed"]
        confirmed = sum(f.status == "confirmed" for f in active)
        print(f"{cid:<24}{f'{report.tests_passed}/{report.tests_failed}/{report.tests_inconclusive}/{report.tests_unvalidated}':>16}"
              f"{f'{confirmed}c/{len(active) - confirmed}s':>12}  {_LABEL[report.decision]}")
    for cid, report in evaluation.reports.items():
        scanners = ", ".join(f"{s.scanner}:{s.status}" for s in report.scanners)
        print(f"\n{cid}: {scanners}")
        for reason in report.reasons[:6]:
            print("  -", reason)
        for finding in [f for f in report.findings if f.status != "dismissed"][:6]:
            line = f" line {finding.line_number}" if finding.line_number else ""
            print(f"  [{finding.status}/{finding.severity}] {finding.rule_id} ({finding.source}){line}: {finding.description}")
            if finding.status == "confirmed":
                print(f"      input {json.dumps(finding.evidence.get('inputs'))} expected "
                      f"{finding.evidence.get('expected')!r} actual {finding.evidence.get('actual')!r}")
        if report.manual_review_properties:
            print("  manual review:", "; ".join(report.manual_review_properties))
    print()
    for note in evaluation.limitations:
        print("NOTE:", note)


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeProof AI Module 10 - Security Verification")
    parser.add_argument("--spec-file", type=Path, required=True)
    parser.add_argument("--oracle-file", type=Path, required=True)
    parser.add_argument("--suite-file", type=Path, required=True)
    parser.add_argument("--implementations-file", type=Path)
    parser.add_argument("--candidate", action="append", default=[], metavar="ID=FILE.py")
    parser.add_argument("--simplification-report", type=Path, help="Module 8 report: also check accepted rewrites")
    parser.add_argument("--adversarial-report", type=Path, help="Module 6 report (comparison policy)")
    parser.add_argument("--no-llm", action="store_true", help="Deterministic threat model, no generated tests")
    parser.add_argument("--model", type=str, help="Model for threat modelling and security tests")
    parser.add_argument("--dismiss", action="append", default=[], metavar="RULE[@CANDIDATE]=REASON",
                        help="Record an explicit human review dismissing a suspected finding")
    parser.add_argument("--manual-review-blocks", action="store_true")
    args = parser.parse_args()

    specification = load_specification(args.spec_file)
    implementations = {cid: Implementation(code) for cid, code in
                       load_candidates(args.implementations_file, args.candidate, specification).items()}
    if args.simplification_report:
        simplification = SimplificationEvaluation.model_validate(load_json(args.simplification_report))
        for rewrite_id, (parent, code) in accepted_rewrites(simplification).items():
            implementations[rewrite_id] = Implementation(code, "rewrite", parent)
    if not implementations:
        raise SystemExit("Provide --implementations-file, --candidate and/or --simplification-report")

    sandbox = DockerSandbox()
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    dismissals = dict(item.split("=", 1) for item in args.dismiss)
    engine = SecurityEngine(
        sandbox=sandbox, use_llm=not args.no_llm,
        threat_model_generator=None if args.no_llm else ThreatModelGenerator(model=args.model),
        test_generator=None if args.no_llm else SecurityTestGenerator(model=args.model),
        policy=SecurityPolicy(manual_review_blocks=args.manual_review_blocks, dismissals=dismissals),
    )
    evaluation = engine.evaluate_all(
        specification, load_oracle(args.oracle_file), load_test_suite(args.suite_file), implementations,
        adversarial_report=load_adversarial_report(args.adversarial_report) if args.adversarial_report else None,
        progress=lambda message: print(message, flush=True),
    )
    path = save_security_report(evaluation)
    print_security_summary(evaluation)
    print("\nSecurity report saved:", path)


if __name__ == "__main__":
    main()
