"""Module 10 orchestration: one threat model and one security test suite per specification,
the same checks for every implementation, and an evidence-based decision per implementation."""

import hashlib
from dataclasses import dataclass, field

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.execution.sandbox import DockerSandbox
from backend.performance.engine import Implementation
from backend.schemas.adversarial import AdversarialReport, ComparisonPolicy
from backend.schemas.oracle import OracleBundle
from backend.schemas.security import (
    ScannerRun,
    SecurityEvaluation,
    SecurityFinding,
    SecurityReport,
    SecurityTestSuite,
    ThreatModel,
)
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.security.ast_scanner import ASTSecurityScanner
from backend.security.bandit_scanner import BanditScanner
from backend.security.dependency_scanner import DependencyScanner
from backend.security.dynamic_tester import DynamicSecurityTester
from backend.security.regression_checker import SecurityRegressionChecker
from backend.security.semgrep_scanner import SemgrepScanner
from backend.security.test_generator import SecurityTestGenerator, generate_validated_security_tests
from backend.security.threat_model import ThreatModelGenerator, deterministic_threat_model, spec_hash

BLOCKING_SUSPECTED = ("high", "critical")

LIMITATIONS = [
    "'Passed scoped checks' means the listed checks completed without blocking findings; it is not a guarantee of security.",
    "LLM-generated threat models may be incomplete; inferred properties cannot produce confirmed findings.",
    "Static analysis (Bandit, AST rules) has false positives and false negatives; its findings are suspected only.",
    "Dynamic checks observe return values and exceptions only; side effects, logging and state are not observed.",
    "An unexpected exception on a security test is treated as inconclusive (MVP policy).",
    "Dependency auditing covers only the candidate's own allowed third-party imports with locally established versions.",
]


@dataclass
class SecurityPolicy:
    mandatory_scanners: tuple[str, ...] = ("bandit",)
    manual_review_blocks: bool = False
    # "rule_id" or "rule_id@candidate_id" -> reason (explicit human review)
    dismissals: dict[str, str] = field(default_factory=dict)


class SecurityEngine:
    def __init__(
        self,
        sandbox: DockerSandbox | None = None,
        threat_model_generator: ThreatModelGenerator | None = None,
        test_generator: SecurityTestGenerator | None = None,
        use_llm: bool = True,
        policy: SecurityPolicy | None = None,
        bandit: BanditScanner | None = None,
        semgrep: SemgrepScanner | None = None,
        dependency: DependencyScanner | None = None,
    ):
        self.sandbox = sandbox or DockerSandbox()
        self.use_llm = use_llm
        self._threat_model_generator = threat_model_generator
        self._test_generator = test_generator
        self.policy = policy or SecurityPolicy()
        self.bandit = bandit or BanditScanner()
        self.semgrep = semgrep or SemgrepScanner()
        self.dependency = dependency or DependencyScanner()
        self.regression = SecurityRegressionChecker()

    # -------------------------------------------------------------- per specification
    def build_threat_model(self, specification: SoftwareSpecification, oracle: OracleBundle) -> ThreatModel:
        if not self.use_llm:
            return deterministic_threat_model(specification, oracle)
        generator = self._threat_model_generator or ThreatModelGenerator()
        try:
            return generator.generate(specification, oracle)
        except Exception as error:  # fall back rather than stop the pipeline
            model = deterministic_threat_model(specification, oracle)
            model.warnings.append(f"LLM threat model failed ({error}); deterministic model used")
            return model

    def build_tests(self, specification, threat_model, oracle, test_suite, comparator) -> SecurityTestSuite:
        generator = None
        if self.use_llm:
            generator = self._test_generator or SecurityTestGenerator()
        return generate_validated_security_tests(
            specification, threat_model, oracle, test_suite, self.sandbox, comparator, generator
        )

    # -------------------------------------------------------------- per implementation
    def evaluate(
        self,
        candidate_id: str,
        implementation: Implementation,
        specification: SoftwareSpecification,
        threat_model: ThreatModel,
        security_tests: SecurityTestSuite,
        comparator: OutputComparator,
    ) -> SecurityReport:
        source = implementation.source_code
        report = SecurityReport(
            candidate_id=candidate_id,
            kind="rewrite" if implementation.kind == "rewrite" else "original",
            parent_candidate_id=implementation.parent_candidate_id,
            source_hash=hashlib.sha256(source.encode("utf-8")).hexdigest(),
            decision="inconclusive",
        )
        timing = any("timing" in f"{p.category} {p.description}".lower() or "constant-time" in p.description.lower()
                     for p in threat_model.security_properties)
        allowed = set(specification.allowed_dependencies)
        for scanner_run, findings in (
            self.bandit.scan(candidate_id, source),
            ASTSecurityScanner(timing_sensitive=timing).scan(candidate_id, source, allowed),
            self.semgrep.scan(candidate_id, source),
            self.dependency.scan(candidate_id, source, specification.allowed_dependencies),
        ):
            scanner_run.mandatory = scanner_run.scanner in self.policy.mandatory_scanners
            report.scanners.append(scanner_run)
            report.findings.extend(findings)

        properties = {p.property_id: p for p in threat_model.security_properties}
        tester = DynamicSecurityTester(self.sandbox, comparator)
        outcomes, dynamic_findings = tester.run(candidate_id, source, specification.entry_point,
                                                security_tests.tests, properties)
        report.dynamic_outcomes = outcomes
        report.findings.extend(dynamic_findings)
        for outcome in outcomes:
            setattr(report, f"tests_{outcome.outcome}", getattr(report, f"tests_{outcome.outcome}") + 1)

        self._apply_dismissals(report.findings, candidate_id)
        self._coverage(report, threat_model)
        self._decide(report)
        return report

    def _apply_dismissals(self, findings: list[SecurityFinding], candidate_id: str) -> None:
        for finding in findings:
            if finding.status == "confirmed":
                continue  # a reproduced violation cannot be dismissed by configuration
            reason = self.policy.dismissals.get(f"{finding.rule_id}@{candidate_id}") or self.policy.dismissals.get(finding.rule_id)
            if reason:
                finding.status = "dismissed"
                finding.dismissal_reason = reason

    def _coverage(self, report: SecurityReport, threat_model: ThreatModel) -> None:
        passed = {o.property_id for o in report.dynamic_outcomes if o.outcome in ("passed", "failed")}
        scanners = {s.scanner: s for s in report.scanners}
        for prop in threat_model.security_properties:
            if prop.verification_method == "manual_review":
                report.manual_review_properties.append(f"{prop.property_id}: {prop.description}")
                continue
            if prop.origin != "explicit_requirement":
                continue  # inferred properties are informative, not coverage requirements
            if prop.verification_method == "dynamic_test":
                covered = prop.property_id in passed
            elif prop.verification_method == "static_analysis":
                covered = scanners.get("bandit", ScannerRun(scanner="bandit", status="unavailable")).status == "success"
            else:  # dependency_audit
                covered = scanners.get("pip-audit", ScannerRun(scanner="pip-audit", status="unavailable")).status in ("success", "not_applicable")
            if not covered:
                report.unverified_properties.append(f"{prop.property_id}: {prop.description}")

    def _decide(self, report: SecurityReport) -> None:
        active = [f for f in report.findings if f.status != "dismissed"]
        confirmed = [f for f in active if f.status == "confirmed"]
        blocking = [f for f in active if f.status == "suspected" and f.severity in BLOCKING_SUSPECTED]
        missing = [s for s in report.scanners if s.mandatory and s.status != "success"]
        reasons = report.reasons
        if confirmed:
            reasons.extend(f"Confirmed violation of {f.rule_id}: {f.description}" for f in confirmed)
        if blocking:
            reasons.extend(f"Suspected {f.severity} finding {f.rule_id} ({f.source}) requires review: {f.description}"
                           for f in blocking)
        if missing:
            reasons.extend(f"Mandatory scanner {s.scanner} {s.status}: {s.message}" for s in missing)
        if report.unverified_properties:
            reasons.extend(f"Required property not verified: {p}" for p in report.unverified_properties)
        if self.policy.manual_review_blocks and report.manual_review_properties:
            reasons.extend(f"Manual review required: {p}" for p in report.manual_review_properties)

        if confirmed:
            report.decision = "failed"
        elif blocking or (self.policy.manual_review_blocks and report.manual_review_properties):
            report.decision = "review_required"
        elif missing or report.unverified_properties:
            report.decision = "inconclusive"
        else:
            report.decision = "passed_scoped_checks"

    # -------------------------------------------------------------- everything
    def evaluate_all(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        test_suite: TestSuite,
        implementations: dict[str, Implementation],
        adversarial_report: AdversarialReport | None = None,
        threat_model: ThreatModel | None = None,
        security_tests: SecurityTestSuite | None = None,
        progress=None,
    ) -> SecurityEvaluation:
        digest = spec_hash(specification)
        for name, artifact in (("Oracle", oracle.specification_hash), ("Test suite", test_suite.specification_hash)):
            if artifact != digest:
                raise ValueError(f"{name} specification mismatch")
        policy: ComparisonPolicy = adversarial_report.comparison_policy if adversarial_report else suggest_policy(specification)
        comparator = OutputComparator(policy)

        threat_model = threat_model or self.build_threat_model(specification, oracle)
        security_tests = security_tests or self.build_tests(specification, threat_model, oracle, test_suite, comparator)
        evaluation = SecurityEvaluation(specification_hash=digest, threat_model=threat_model,
                                        security_tests=security_tests, limitations=list(LIMITATIONS))

        ordered = sorted(implementations.items(), key=lambda item: item[1].kind == "rewrite")
        for index, (candidate_id, implementation) in enumerate(ordered, start=1):
            if implementation.kind == "reference":
                continue
            if progress:
                progress(f"[{index}/{len(ordered)}] Security checks for {candidate_id}")
            report = self.evaluate(candidate_id, implementation, specification, threat_model, security_tests, comparator)
            parent = evaluation.reports.get(implementation.parent_candidate_id or "")
            if implementation.kind == "rewrite" and parent is not None:
                report.regression = self.regression.compare(parent, report)
                if report.regression.regressed:
                    report.reasons.append(
                        "Security regression versus original: " + ", ".join(
                            report.regression.newly_failing_tests + report.regression.new_static_signatures))
                    if report.decision == "passed_scoped_checks":
                        report.decision = "review_required"
            evaluation.reports[candidate_id] = report
        return evaluation
