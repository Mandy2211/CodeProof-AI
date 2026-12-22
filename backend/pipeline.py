"""End-to-end CodeProof pipeline: Modules 1-11 as orchestration adapters over the
existing modules. Every stage can start from a saved artifact instead of calling an LLM,
and every stage's artifact is saved, so a run is reproducible and resumable.
"""

import json
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from backend.adversarial import save_adversarial_report
from backend.adversarial.engine import AdaptiveTestingEngine
from backend.adversarial.targeted_generator import TargetedGenerator
from backend.evidence.collector import EvidenceCollector, compute_research_metrics
from backend.evidence.report_generator import ReportGenerator, new_evaluation_id
from backend.evidence.reproducibility import capture_environment, hash_source, utc_timestamp
from backend.execution.orchestrator import ExecutionOrchestrator, candidates_from_batch, save_report, specification_hash
from backend.execution.sandbox import DockerSandbox
from backend.performance import save_performance_report
from backend.performance.engine import PROFILING_CONFIG, Implementation, PerformanceEngine
from backend.pipeline_io import (
    load_execution_report,
    load_json,
    load_oracle,
    load_specification,
    load_test_suite,
)
from backend.quality import save_quality_report
from backend.quality.analyzer import CodeQualityAnalyzer
from backend.quality.comparison import compare_quality, eligible_from_adversarial
from backend.ranking import save_ranking_report
from backend.ranking.aggregator import CandidateInfo, build_candidate_metrics, rewrite_speedups
from backend.ranking.engine import RankingEngine
from backend.schemas.evidence import FinalReport
from backend.schemas.execution import ExecutionConfig
from backend.schemas.implementation import ImplementationBatch
from backend.schemas.quality import QualityEvaluation
from backend.schemas.ranking import RankingConfig
from backend.security import save_security_report
from backend.security.engine import LIMITATIONS as SECURITY_LIMITATIONS
from backend.security.engine import SecurityEngine
from backend.simplification import accepted_rewrites, save_simplification_report
from backend.simplification.engine import SimplificationEngine
from backend.simplification.generator import SimplificationGenerator

STAGES = [
    ("specification", "M1 Requirement extraction", 5),
    ("implementations", "M2 Multi-LLM generation", 10),
    ("oracle", "M3 Oracle generation", 10),
    ("tests", "M4 Test generation", 8),
    ("execution", "M5 Sandboxed execution", 10),
    ("adversarial", "M6 Adversarial testing", 15),
    ("quality", "M7 Structural analysis", 4),
    ("simplification", "M8 Verified simplification", 12),
    ("performance", "M9 Performance profiling", 10),
    ("security", "M10 Security verification", 11),
    ("ranking", "M11 Ranking & evidence", 5),
]

PIPELINE_LIMITATIONS = [
    "Supports bounded Python functions evaluated in a sandbox, not full applications.",
    "Correctness evidence is limited to the executed tests; equivalence of rewrites is shown, not proven.",
    "Rankings are relative to this candidate set and the active policy.",
    "Performance figures are environment-dependent; differences below the noise floor are treated as ties.",
    "No performance failures are reported: no performance requirement or budget was specified.",
]


class PipelineCancelled(Exception):
    pass


@dataclass
class PipelineOptions:
    requirement: str | None = None
    spec_file: str | None = None
    implementations_file: str | None = None
    oracle_file: str | None = None
    suite_file: str | None = None
    execution_file: str | None = None
    use_llm_adversarial: bool = True
    use_llm_simplification: bool = True
    use_llm_security: bool = True
    run_performance: bool = True
    max_tests: int = 20
    adversarial_rounds: int = 2
    tests_per_round: int = 8
    timeout_seconds: float = 3.0
    ranking: RankingConfig = field(default_factory=RankingConfig)


@dataclass
class PipelineContext:
    """Progress reporting and cooperative cancellation (checked between stages)."""

    on_progress: Callable[[str, str, float], None] | None = None
    on_log: Callable[[str], None] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    artifact_paths: dict[str, str] = field(default_factory=dict)

    def log(self, message: str) -> None:
        if self.on_log:
            self.on_log(message)

    def stage(self, key: str) -> None:
        if self.cancel_event.is_set():
            raise PipelineCancelled("Evaluation cancelled")
        done = 0
        for name, label, weight in STAGES:
            if name == key:
                if self.on_progress:
                    self.on_progress(key, label, done / sum(w for *_, w in STAGES))
                self.log(f"== {label}")
                return
            done += weight

    def saved(self, key: str, path: Path) -> None:
        self.artifact_paths[key] = str(path)
        self.log(f"   saved {path}")


def _save_specification(specification, model: str | None) -> Path:
    directory = Path("artifacts/specifications")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{uuid.uuid4().hex}.json"
    path.write_text(json.dumps({"specification": specification.model_dump(), "metadata": {"model_used": model}},
                               indent=2), encoding="utf-8")
    return path


def _save_model(obj, directory: str) -> Path:
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    target = path / f"{uuid.uuid4().hex}.json"
    target.write_text(obj.model_dump_json(indent=2), encoding="utf-8")
    return target


def run_pipeline(options: PipelineOptions, context: PipelineContext | None = None) -> tuple[FinalReport, Path]:
    ctx = context or PipelineContext()
    models: dict[str, str | None] = {}
    warnings: list[str] = []
    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=options.timeout_seconds))
    sandbox.check_available()

    # ---------------------------------------------------------------- M1
    ctx.stage("specification")
    if options.spec_file:
        specification = load_specification(options.spec_file)
        ctx.log(f"   loaded {options.spec_file}")
    elif options.requirement:
        from backend.requirements.extractor import RequirementExtractor
        extractor = RequirementExtractor()
        specification = extractor.extract(options.requirement)
        models["specification"] = getattr(extractor, "last_model_used", None)
        ctx.saved("specification", _save_specification(specification, models["specification"]))
    else:
        raise ValueError("Provide a requirement or a specification artifact")
    if specification.unresolved_requirements:
        warnings.append("Unresolved requirements: " + "; ".join(specification.unresolved_requirements))
        ctx.log("   warning: specification has unresolved requirements; results depend on stated assumptions")

    # ---------------------------------------------------------------- M2
    ctx.stage("implementations")
    if options.implementations_file:
        batch = ImplementationBatch.model_validate(load_json(options.implementations_file))
    else:
        from backend.generation.generator import MultiLLMGenerator
        batch = MultiLLMGenerator().generate(specification)
        ctx.saved("implementations", _save_model(batch, "artifacts/implementations"))
    candidates = candidates_from_batch(batch, specification)
    model_names = {c.candidate_id: c.model if "/" in c.model else f"{c.provider}/{c.model}" for c in batch.candidates}
    for c in batch.candidates:
        if c.candidate_id not in candidates:
            warnings.append(f"{c.candidate_id} ({c.model}) unusable: {c.error or c.status}")
    if not candidates:
        raise ValueError("No usable candidate implementations were generated")
    ctx.log(f"   {len(candidates)} usable candidate(s): {', '.join(candidates)}")

    # ---------------------------------------------------------------- M3
    ctx.stage("oracle")
    if options.oracle_file:
        oracle = load_oracle(options.oracle_file)
    else:
        from backend.oracle.builder import OracleBuilder
        oracle = OracleBuilder().build(specification)
        ctx.saved("oracle", _save_model(oracle, "artifacts/oracles"))
    models["reference"] = oracle.reference_model
    if oracle.status != "reviewed":
        warnings.append(f"Oracle status is '{oracle.status}': reference-based evidence is weaker")

    # ---------------------------------------------------------------- M4
    ctx.stage("tests")
    if options.suite_file:
        test_suite = load_test_suite(options.suite_file)
    else:
        from backend.testing.builder import TestSuiteBuilder
        test_suite = TestSuiteBuilder().build(specification, oracle)
        ctx.saved("tests", _save_model(test_suite, "artifacts/test_suites"))
    ctx.log(f"   {len(test_suite.test_cases)} test case(s)")

    # ---------------------------------------------------------------- M5
    ctx.stage("execution")
    execution = load_execution_report(options.execution_file) if options.execution_file else None
    if execution is None or not set(candidates) <= set(execution.candidate_ids):
        execution = ExecutionOrchestrator(sandbox).execute_suite(
            specification, candidates, oracle, test_suite, max_tests=options.max_tests)
        ctx.saved("execution", save_report(execution))

    # ---------------------------------------------------------------- M6
    ctx.stage("adversarial")
    adversarial_engine = AdaptiveTestingEngine(
        sandbox=sandbox, use_llm=options.use_llm_adversarial,
        generator=TargetedGenerator() if options.use_llm_adversarial else None,
    )
    adversarial = adversarial_engine.evaluate(
        specification=specification, candidates=candidates, oracle=oracle, test_suite=test_suite,
        baseline_report=execution, rounds=options.adversarial_rounds, tests_per_round=options.tests_per_round,
    )
    models["adversarial"] = adversarial.generation_model
    ctx.saved("adversarial", save_adversarial_report(adversarial))

    # ---------------------------------------------------------------- M7
    ctx.stage("quality")
    eligible, excluded = eligible_from_adversarial(adversarial)
    quality_reports = CodeQualityAnalyzer(use_ruff=True).analyze_all(candidates)
    quality = QualityEvaluation(reports=quality_reports, comparison=compare_quality(quality_reports, eligible, excluded))
    ctx.saved("quality", save_quality_report(quality))

    # ---------------------------------------------------------------- M8
    ctx.stage("simplification")
    simplification_engine = SimplificationEngine(
        sandbox=sandbox, use_llm=options.use_llm_simplification, policy=adversarial.comparison_policy,
        generator=SimplificationGenerator() if options.use_llm_simplification else None,
    )
    simplification = simplification_engine.evaluate(
        specification, oracle, test_suite, candidates, execution, adversarial)
    models["simplification"] = simplification.generation_model
    ctx.saved("simplification", save_simplification_report(simplification))

    implementations = {cid: Implementation(code) for cid, code in candidates.items()}
    for rewrite_id, (parent, code) in accepted_rewrites(simplification).items():
        implementations[rewrite_id] = Implementation(code, "rewrite", parent)
    ctx.log(f"   {len(implementations) - len(candidates)} accepted rewrite(s)")

    # ---------------------------------------------------------------- M9
    ctx.stage("performance")
    performance = None
    if options.run_performance:
        try:
            performance = PerformanceEngine(sandbox=DockerSandbox(config=PROFILING_CONFIG)).evaluate(
                specification=specification, oracle=oracle, test_suite=test_suite,
                implementations=implementations, adversarial_report=adversarial)
            ctx.saved("performance", save_performance_report(performance))
        except Exception as error:  # profiling problems must not hide correctness/security evidence
            warnings.append(f"Performance analysis failed: {error}")
            ctx.log(f"   warning: performance analysis failed: {error}")

    # ---------------------------------------------------------------- M10
    ctx.stage("security")
    security = SecurityEngine(sandbox=sandbox, use_llm=options.use_llm_security).evaluate_all(
        specification, oracle, test_suite, implementations, adversarial_report=adversarial,
        progress=lambda message: ctx.log("   " + message))
    models["security"] = security.threat_model.generation_model
    ctx.saved("security", save_security_report(security))

    # ---------------------------------------------------------------- M11
    ctx.stage("ranking")
    evaluation_id = new_evaluation_id()
    infos = {cid: CandidateInfo(code, model_names.get(cid, "unknown")) for cid, code in candidates.items()}
    for rid, implementation in implementations.items():
        if implementation.kind == "rewrite":
            parent = implementation.parent_candidate_id
            infos[rid] = CandidateInfo(implementation.source_code, f"{model_names.get(parent, 'unknown')} + rewrite",
                                       "rewrite", parent)
    metrics = build_candidate_metrics(infos, adversarial, quality.reports, simplification, performance, security)
    speedups = rewrite_speedups(performance)
    ranking = RankingEngine(options.ranking).rank(metrics, speedups)
    ctx.saved("ranking", save_ranking_report(ranking))

    report, directory = assemble_final_report(
        evaluation_id, specification, infos, ranking, speedups, oracle, test_suite, execution, adversarial,
        quality, simplification, performance, security, sandbox, models, warnings, options, ctx.artifact_paths)
    ctx.log(f"   final report: {directory / 'final_report.json'}")
    if ctx.on_progress:
        ctx.on_progress("done", "Complete", 1.0)
    return report, directory


def assemble_final_report(evaluation_id, specification, infos, ranking, speedups, oracle, test_suite, execution,
                          adversarial, quality, simplification, performance, security, sandbox, models, warnings,
                          options, artifact_paths, inspect_sandbox: bool = True,
                          report_generator: ReportGenerator | None = None) -> tuple[FinalReport, Path]:
    sources = {cid: info.source_code for cid, info in infos.items()}
    # include rejected rewrites so their regression evidence links to real code
    for metric in ranking.candidates.values():
        if metric.candidate_id not in sources and simplification is not None:
            for rep in simplification.reports.values():
                for evaluation in rep.evaluations:
                    if evaluation.rewrite.rewrite_id == metric.candidate_id:
                        sources[metric.candidate_id] = evaluation.rewrite.source_code
    property_texts = {p.property_id: f"{p.description} (requirement: {p.requirement})" for p in oracle.properties}
    evidence = EvidenceCollector(evaluation_id, sources, property_texts=property_texts).collect_all(
        adversarial, security, simplification)
    decisions = ranking.decisions
    confirmed_security = sum(1 for e in evidence if e.failure_type == "security" and e.confidence == "confirmed")
    distinct = {(e.candidate_id, e.failure_type, e.requirement_id, e.discovery_method)
                for e in evidence if e.confidence == "confirmed"}
    report = FinalReport(
        evaluation_id=evaluation_id, created_at=utc_timestamp(),
        specification_hash=specification_hash(specification), specification=specification.model_dump(mode="json"),
        candidates={cid: {"source_hash": hash_source(src), "source_code": src,
                          "model": ranking.candidates[cid].model_name if cid in ranking.candidates else "unknown",
                          "type": ranking.candidates[cid].candidate_type if cid in ranking.candidates else "original",
                          "parent": ranking.candidates[cid].parent_candidate_id if cid in ranking.candidates else None}
                    for cid, src in sources.items()},
        summary={
            "implementations": len(ranking.candidates),
            "eligible": len(ranking.eligible),
            "rejected": sum(d.status == "rejected" for d in decisions.values()),
            "held": sum(d.status in ("review_required", "insufficient_evidence") for d in decisions.values()),
            "test_inputs": adversarial.metrics.total_tests if adversarial else len(test_suite.test_cases),
            "distinct_failure_cases": len(distinct),
            "security_violations": confirmed_security,
            "recommended": ranking.recommended_candidate_id,
            "rewrite_speedups": speedups,
            "warnings": warnings,
            "artifact_paths": artifact_paths,
            "options": {k: v for k, v in vars(options).items() if k != "ranking"} if options else {},
        },
        ranking=ranking, evidence=evidence,
        research_metrics=compute_research_metrics(list(ranking.candidates), adversarial, simplification,
                                                  performance, security),
        environment=capture_environment(sandbox, models, {"test_suite": test_suite.seed}, inspect_sandbox),
        limitations=PIPELINE_LIMITATIONS + (security.limitations if security else SECURITY_LIMITATIONS),
    )
    directory = (report_generator or ReportGenerator()).write(report, sources, {
        "oracle": oracle, "test_suite": test_suite, "execution": execution, "adversarial": adversarial,
        "quality": quality, "simplification": simplification, "performance": performance,
        "security": security, "ranking": ranking,
    })
    return report, directory
