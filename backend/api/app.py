"""CodeProof AI REST API + dashboard host.

Local use only: it drives a code-execution sandbox, so bind to 127.0.0.1 and never
expose it as a public arbitrary-code execution service.
"""

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from backend.api.jobs import JobManager
from backend.evidence.report_generator import EVALUATIONS_DIR, FINAL_REPORTS_DIR, valid_evaluation_id
from backend.evidence.reproducibility import redact
from backend.execution.orchestrator import specification_hash
from backend.pipeline import STAGES, PipelineOptions
from backend.ranking.engine import RankingEngine
from backend.schemas.evidence import FinalReport
from backend.schemas.implementation import ImplementationBatch
from backend.schemas.ranking import DEFAULT_WEIGHTS, RankingConfig
from backend.schemas.specification import SoftwareSpecification

ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIST = ROOT / "frontend" / "dist"
ARTIFACT_DIRS = {
    "specifications": Path("artifacts/specifications"),
    "implementations": Path("artifacts/implementations"),
    "oracles": Path("artifacts/oracles"),
    "test_suites": Path("artifacts/test_suites"),
    "executions": Path("artifacts/executions"),
}
REPORT_FILES = {"execution", "correctness", "quality", "simplification", "performance", "security", "ranking"}
_HEX32 = re.compile(r"^[0-9a-f]{32}$")
PRESETS = {
    "balanced": dict(DEFAULT_WEIGHTS),
    "speed": {"median_runtime_ms": 0.6, "peak_memory_kb": 0.1, "sloc": 0.15, "cyclomatic_complexity": 0.15},
    "memory": {"median_runtime_ms": 0.15, "peak_memory_kb": 0.6, "sloc": 0.1, "cyclomatic_complexity": 0.15},
    "simplicity": {"median_runtime_ms": 0.1, "peak_memory_kb": 0.1, "sloc": 0.45, "cyclomatic_complexity": 0.35},
}


class LLMToggles(BaseModel):
    adversarial: bool = False
    simplification: bool = False
    security: bool = False


class EvaluationRequest(BaseModel):
    requirement: str | None = Field(default=None, max_length=8000)
    spec_id: str | None = None
    implementations_id: str | None = None
    oracle_id: str | None = None
    suite_id: str | None = None
    execution_id: str | None = None
    use_llm: LLMToggles = Field(default_factory=LLMToggles)
    run_performance: bool = True
    ranking: RankingConfig = Field(default_factory=RankingConfig)


class RerankRequest(BaseModel):
    weights: dict[str, float] | None = None
    minimum_verified_tests: int | None = Field(default=None, ge=0, le=10000)
    require_performance: bool | None = None
    require_security: bool | None = None
    hold_suspected_failures: bool | None = None


def _artifact_path(kind: str, artifact_id: str | None) -> str | None:
    if not artifact_id:
        return None
    if not _HEX32.fullmatch(artifact_id):
        raise HTTPException(400, f"Invalid {kind} id")
    path = ARTIFACT_DIRS[kind] / f"{artifact_id}.json"
    if not path.is_file():
        raise HTTPException(404, f"{kind} artifact {artifact_id} not found")
    return str(path)


@lru_cache(maxsize=512)
def _describe(kind: str, path: str, mtime: float) -> dict[str, Any] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if kind == "specifications":
            spec = SoftwareSpecification.model_validate(data.get("specification", data))
            return {"spec_hash": specification_hash(spec), "title": spec.title, "entry_point": spec.entry_point,
                    "unresolved": len(spec.unresolved_requirements)}
        if kind == "implementations":
            batch = ImplementationBatch.model_validate(data)
            usable = [c.candidate_id for c in batch.candidates if c.status == "generated" and c.syntax_valid]
            return {"spec_hash": specification_hash(batch.specification), "title": batch.spec_title,
                    "candidates": usable, "models": [c.model for c in batch.candidates]}
        if kind == "oracles":
            return {"spec_hash": data["specification_hash"], "status": data.get("status"),
                    "properties": len(data.get("properties", []))}
        if kind == "test_suites":
            return {"spec_hash": data["specification_hash"], "test_cases": len(data.get("test_cases", []))}
        if kind == "executions":
            return {"spec_hash": data["specification_hash"], "candidates": data.get("candidate_ids", []),
                    "records": len(data.get("records", []))}
    except (OSError, ValueError, KeyError, ValidationError):
        return None
    return None


def _load_final(evaluation_id: str) -> FinalReport:
    if not valid_evaluation_id(evaluation_id):
        raise HTTPException(400, "Invalid evaluation id")
    path = EVALUATIONS_DIR / evaluation_id / "final_report.json"
    if not path.is_file():
        path = FINAL_REPORTS_DIR / f"{evaluation_id}.json"
    if not path.is_file():
        raise HTTPException(404, "Evaluation not found")
    return FinalReport.model_validate_json(path.read_text(encoding="utf-8"))


def create_app(job_manager: JobManager | None = None) -> FastAPI:
    app = FastAPI(title="CodeProof AI", version="1.0",
                  description="Verification-guided evaluation of LLM-generated code (local use only)")
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["*"])
    jobs = job_manager or JobManager()
    app.state.jobs = jobs

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        from backend.config import get_configured_providers
        from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError
        from backend.security.bandit_scanner import bandit_version
        try:
            DockerSandbox().check_available()
            sandbox = {"ok": True, "message": "Docker sandbox ready"}
        except SandboxUnavailableError as error:
            sandbox = {"ok": False, "message": str(error)}
        try:
            providers = get_configured_providers()
        except Exception:  # configuration problems should not break the health check
            providers = []
        return {"sandbox": sandbox, "llm_providers": providers, "bandit": bandit_version()}

    @app.get("/api/config")
    def config() -> dict[str, Any]:
        return {"default_weights": DEFAULT_WEIGHTS, "presets": PRESETS,
                "ranking_defaults": RankingConfig().model_dump(),
                "stages": [{"key": k, "label": l} for k, l, _ in STAGES]}

    @app.get("/api/artifacts")
    def artifacts() -> dict[str, list[dict[str, Any]]]:
        result: dict[str, list[dict[str, Any]]] = {}
        for kind, directory in ARTIFACT_DIRS.items():
            items = []
            for path in sorted(directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                if not _HEX32.fullmatch(path.stem):
                    continue
                described = _describe(kind, str(path), path.stat().st_mtime)
                if described is not None:
                    items.append({"id": path.stem, "modified": path.stat().st_mtime, **described})
            result[kind] = items
        return result

    @app.post("/api/evaluations", status_code=202)
    def start_evaluation(request: EvaluationRequest) -> dict[str, Any]:
        if not request.requirement and not request.spec_id:
            raise HTTPException(400, "Provide a requirement or a saved specification")
        try:
            RankingEngine(request.ranking).rank([])  # validates weights early
        except ValueError as error:
            raise HTTPException(400, str(error))
        options = PipelineOptions(
            requirement=None if request.spec_id else request.requirement,
            spec_file=_artifact_path("specifications", request.spec_id),
            implementations_file=_artifact_path("implementations", request.implementations_id),
            oracle_file=_artifact_path("oracles", request.oracle_id),
            suite_file=_artifact_path("test_suites", request.suite_id),
            execution_file=_artifact_path("executions", request.execution_id),
            use_llm_adversarial=request.use_llm.adversarial,
            use_llm_simplification=request.use_llm.simplification,
            use_llm_security=request.use_llm.security,
            run_performance=request.run_performance, ranking=request.ranking,
        )
        title = (request.requirement or "")[:80] or f"Saved specification {request.spec_id[:8]}"
        job = jobs.submit(title, options)
        return job.to_dict()

    @app.get("/api/jobs")
    def list_jobs() -> list[dict[str, Any]]:
        return jobs.list()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, Any]:
        job = jobs.jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return redact(job.to_dict())

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, Any]:
        job = jobs.cancel(job_id)
        if job is None:
            raise HTTPException(404, "Job not found")
        return job.to_dict(include_logs=False)

    @app.get("/api/evaluations")
    def list_evaluations() -> list[dict[str, Any]]:
        items = []
        for path in sorted(FINAL_REPORTS_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if not valid_evaluation_id(path.stem):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            items.append({"evaluation_id": data["evaluation_id"], "created_at": data["created_at"],
                          "title": data["specification"].get("title"),
                          "entry_point": data["specification"].get("entry_point"),
                          "recommended": data["ranking"].get("recommended_candidate_id"),
                          "summary": {k: v for k, v in data.get("summary", {}).items()
                                      if k in ("implementations", "eligible", "rejected", "held",
                                               "security_violations", "distinct_failure_cases")}})
        return items

    @app.get("/api/evaluations/{evaluation_id}")
    def get_evaluation(evaluation_id: str) -> JSONResponse:
        return JSONResponse(redact(_load_final(evaluation_id).model_dump(mode="json")))

    @app.get("/api/evaluations/{evaluation_id}/reports/{name}")
    def get_report(evaluation_id: str, name: str) -> JSONResponse:
        if not valid_evaluation_id(evaluation_id) or name not in REPORT_FILES:
            raise HTTPException(400, "Invalid report request")
        path = EVALUATIONS_DIR / evaluation_id / "reports" / f"{name}.json"
        if not path.is_file():
            raise HTTPException(404, f"No {name} report for this evaluation")
        return JSONResponse(redact(json.loads(path.read_text(encoding="utf-8"))))

    @app.post("/api/evaluations/{evaluation_id}/rerank")
    def rerank(evaluation_id: str, request: RerankRequest) -> JSONResponse:
        report = _load_final(evaluation_id)
        updates = {k: v for k, v in request.model_dump().items() if v is not None}
        config = report.ranking.config.model_copy(update=updates)
        try:
            ranking = RankingEngine(config).rank(list(report.ranking.candidates.values()),
                                                 report.summary.get("rewrite_speedups") or {})
        except ValueError as error:
            raise HTTPException(400, str(error))
        return JSONResponse(redact(ranking.model_dump(mode="json")))

    if FRONTEND_DIST.is_dir():
        app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(404)
            candidate = (FRONTEND_DIST / full_path).resolve()
            if full_path and candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
                return FileResponse(candidate)
            return FileResponse(FRONTEND_DIST / "index.html")
    else:
        @app.get("/", include_in_schema=False)
        def no_frontend() -> dict[str, str]:
            return {"message": "Frontend not built. Run: cd frontend && npm install && npm run build. API docs: /docs"}

    return app
