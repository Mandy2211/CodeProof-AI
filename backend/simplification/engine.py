"""Module 8 engine: generate rewrites, then let independent evidence decide."""

import ast
import hashlib

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.execution.orchestrator import REFERENCE_ID
from backend.execution.sandbox import DockerSandbox
from backend.quality.analyzer import CodeQualityAnalyzer
from backend.schemas.adversarial import AdversarialReport, ComparisonPolicy
from backend.schemas.execution import ExecutionReport
from backend.schemas.oracle import OracleBundle
from backend.schemas.quality import QualityReport
from backend.schemas.simplification import (
    RewriteCandidate,
    RewriteEvaluation,
    SimplificationEvaluation,
    SimplificationReport,
)
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite
from backend.simplification.ast_transformer import ASTSimplifier
from backend.simplification.comparator import structural_delta
from backend.simplification.generator import SimplificationGenerator
from backend.simplification.opportunity_detector import OpportunityDetector
from backend.simplification.regression_suite import RegressionContext, build_regression_suite
from backend.simplification.validator import RewriteValidator
from backend.simplification.verifier import RegressionVerifier


MIN_COMPARABLE_TESTS = 5
MAX_INCONCLUSIVE_FRACTION = 0.2

LIMITATIONS = [
    "'provisionally_accepted' means behaviour was preserved on a finite regression suite, not proven equivalent.",
    "A rewrite preserves the original's behaviour, including its bugs; correctness evidence stays with Module 6.",
    "ast.unparse drops comments and normalizes formatting in AST rewrites.",
    "Performance and security of rewrites are pending (Modules 9 and 10).",
]


def _spec_hash(specification: SoftwareSpecification) -> str:
    return hashlib.sha256(specification.model_dump_json().encode("utf-8")).hexdigest()


def _same_code(a: str, b: str) -> bool:
    try:
        return ast.dump(ast.parse(a)) == ast.dump(ast.parse(b))
    except SyntaxError:
        return a.strip() == b.strip()


class SimplificationEngine:
    """Generate (AST + LLM) -> validate -> structural check -> regression -> properties."""

    def __init__(
        self,
        sandbox: DockerSandbox | None = None,
        generator: SimplificationGenerator | None = None,
        use_llm: bool = True,
        policy: ComparisonPolicy | None = None,
        quality_analyzer: CodeQualityAnalyzer | None = None,
        max_property_checks: int = 10,
    ):
        self.sandbox = sandbox or DockerSandbox()
        self._generator = generator
        self.use_llm = use_llm
        self.policy = policy
        self.quality_analyzer = quality_analyzer or CodeQualityAnalyzer(use_ruff=True)
        self.detector = OpportunityDetector()
        self.ast_simplifier = ASTSimplifier()
        self.validator = RewriteValidator()
        self.max_property_checks = max_property_checks

    @property
    def generator(self) -> SimplificationGenerator:
        if self._generator is None:
            self._generator = SimplificationGenerator()
        return self._generator

    # ---------------------------------------------------------------- rewrites

    def propose(
        self,
        candidate_id: str,
        source_code: str,
        specification: SoftwareSpecification,
        quality_report: QualityReport,
        opportunities,
        counterexamples,
        warnings: list[str],
    ) -> list[RewriteCandidate]:
        rewrites: list[RewriteCandidate] = []
        try:
            simplified, changes = self.ast_simplifier.simplify(source_code)
            if changes:
                rewrites.append(RewriteCandidate(
                    rewrite_id=f"{candidate_id}__ast",
                    original_candidate_id=candidate_id,
                    source_code=simplified,
                    strategy="ast",
                    explanation="Deterministic conservative AST transformations",
                    transformations=changes,
                ))
        except SyntaxError as error:
            warnings.append(f"AST simplification skipped: {error}")

        if self.use_llm:
            print(f"  Requesting LLM rewrite for {candidate_id}...", flush=True)
            try:
                rewrite = self.generator.generate(
                    candidate_id, source_code, specification, quality_report,
                    opportunities, counterexamples,
                )
                duplicate = any(_same_code(rewrite.source_code, r.source_code) for r in rewrites)
                if _same_code(rewrite.source_code, source_code):
                    warnings.append("LLM rewrite is identical to the original")
                elif duplicate:
                    warnings.append("LLM rewrite is identical to the AST rewrite")
                else:
                    rewrites.append(rewrite)
            except Exception as error:  # noqa: BLE001 - keep going without the LLM
                warnings.append(f"LLM rewrite failed: {type(error).__name__}: {str(error)[:200]}")
        return rewrites

    # -------------------------------------------------------------- evaluation

    def evaluate_rewrite(
        self,
        rewrite: RewriteCandidate,
        original_code: str,
        original_quality: QualityReport,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        context: RegressionContext,
        verifier: RegressionVerifier,
    ) -> RewriteEvaluation:
        evaluation = RewriteEvaluation(rewrite=rewrite, status="rejected")
        checks = evaluation.checks

        errors = self.validator.validate(original_code, rewrite.source_code, specification)
        checks["static_validation"] = not errors
        if errors:
            evaluation.reasons.extend(errors)
            return evaluation

        new_quality = self.quality_analyzer.analyze(rewrite.source_code, rewrite.rewrite_id)
        evaluation.structure = structural_delta(original_quality, new_quality)
        checks["structural_improvement"] = bool(evaluation.structure and evaluation.structure.improved)
        if not checks["structural_improvement"]:
            evaluation.reasons.append(
                "Insufficient structural improvement"
                + (f": {evaluation.structure.reason}" if evaluation.structure else "")
            )
            return evaluation

        print(f"  Verifying {rewrite.rewrite_id} on {len(context.tests)} regression tests...", flush=True)
        candidate_id = rewrite.original_candidate_id
        verification = verifier.verify(
            original_code,
            rewrite.source_code,
            specification.entry_point,
            context.tests,
            known_original=context.known_results.get(candidate_id),
            known_reference=context.known_results.get(REFERENCE_ID),
            reference_code=oracle.reference.source_code,
        )
        evaluation.verification = verification
        checks["regression_preserved"] = not verification.failures
        if verification.failures:
            evaluation.reasons.extend(
                f"{f.test_id} ({f.source}): {f.reason}" for f in verification.failures
            )
            return evaluation

        verifier.verify_properties(
            rewrite.source_code,
            specification.entry_point,
            context.property_history.get(candidate_id, []),
            {prop.property_id: prop for prop in oracle.properties},
            verification,
            max_checks=self.max_property_checks,
            original_code=original_code,
            baseline_inputs=[test.inputs for test in context.tests if not test.holdout],
        )
        checks["properties_preserved"] = not verification.property_regressions
        if verification.property_regressions:
            evaluation.reasons.extend(
                f"Property regression: {item}" for item in verification.property_regressions
            )
            return evaluation

        checks["performance_verified"] = None  # Module 9
        checks["security_verified"] = None     # Module 10

        comparable = verification.tests_run - verification.tests_inconclusive
        if (
            comparable < MIN_COMPARABLE_TESTS
            or verification.tests_inconclusive > MAX_INCONCLUSIVE_FRACTION * verification.tests_run
        ):
            evaluation.status = "inconclusive"
            evaluation.reasons.append(
                f"Only {comparable} comparable tests ({verification.tests_inconclusive} inconclusive)"
            )
            return evaluation

        evaluation.status = "provisionally_accepted"
        return evaluation

    def run(
        self,
        candidate_id: str,
        source_code: str,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        context: RegressionContext,
        verifier: RegressionVerifier,
        counterexamples=None,
        reliability_note: str = "",
    ) -> SimplificationReport:
        report = SimplificationReport(
            candidate_id=candidate_id,
            original_source=source_code,
            reliability_note=reliability_note,
        )
        quality = self.quality_analyzer.analyze(source_code, candidate_id)
        if quality.analysis_status != "success":
            report.warnings.append(f"Original could not be analysed: {quality.error_message}")
            return report
        report.opportunities = self.detector.detect(quality)

        rewrites = self.propose(
            candidate_id, source_code, specification, quality,
            report.opportunities, counterexamples or [], report.warnings,
        )
        if not rewrites:
            report.warnings.append("No rewrite proposed; original preserved")

        for rewrite in rewrites:
            report.evaluations.append(self.evaluate_rewrite(
                rewrite, source_code, quality, specification, oracle, context, verifier,
            ))

        accepted = [
            e for e in report.evaluations
            if e.status == "provisionally_accepted" and e.structure is not None
        ]
        if accepted:
            best = min(accepted, key=lambda e: (e.structure.rewritten_sloc, e.structure.rewritten_ast_nodes))
            report.best_rewrite_id = best.rewrite.rewrite_id
        return report

    def evaluate(
        self,
        specification: SoftwareSpecification,
        oracle: OracleBundle,
        test_suite: TestSuite,
        candidates: dict[str, str],
        execution_report: ExecutionReport,
        adversarial_report: AdversarialReport | None = None,
        max_regression_tests: int = 40,
        holdout_count: int = 10,
    ) -> SimplificationEvaluation:
        spec_hash = _spec_hash(specification)
        for name, artifact_hash in (
            ("Oracle", oracle.specification_hash),
            ("Test suite", test_suite.specification_hash),
            ("Execution report", execution_report.specification_hash),
        ):
            if artifact_hash != spec_hash:
                raise ValueError(f"{name} specification mismatch")
        if adversarial_report is not None and adversarial_report.specification_hash != spec_hash:
            raise ValueError("Adversarial report specification mismatch")

        policy = self.policy
        if policy is None:
            policy = adversarial_report.comparison_policy if adversarial_report else suggest_policy(specification)
        verifier = RegressionVerifier(self.sandbox, OutputComparator(policy))
        context = build_regression_suite(
            specification, test_suite, execution_report, adversarial_report,
            max_tests=max_regression_tests, holdout_count=holdout_count,
        )

        reports: dict[str, SimplificationReport] = {}
        for index, (candidate_id, source_code) in enumerate(candidates.items(), start=1):
            print(f"[{index}/{len(candidates)}] Simplifying {candidate_id}", flush=True)
            counterexamples, note = [], ""
            if adversarial_report is not None:
                counterexamples = [
                    f for f in adversarial_report.run.failures if f.candidate_id == candidate_id
                ]
                reliability = adversarial_report.metrics.per_candidate.get(candidate_id)
                if reliability is not None:
                    note = (
                        f"Original has {reliability.confirmed_failure_tests} confirmed and "
                        f"{reliability.suspected_failure_tests} suspected failure test(s); "
                        "a rewrite preserves behaviour, not correctness."
                    )
            reports[candidate_id] = self.run(
                candidate_id, source_code, specification, oracle, context, verifier,
                counterexamples, note,
            )

        generation_model = None
        if self.use_llm and self._generator is not None:
            generation_model = self._generator.last_model_used or self._generator.model
        return SimplificationEvaluation(
            specification_hash=spec_hash,
            comparison_mode=policy.mode,
            regression_suite_size=len(context.tests),
            holdout_size=context.holdout_size,
            generation_model=generation_model,
            reports=reports,
            limitations=LIMITATIONS,
        )
