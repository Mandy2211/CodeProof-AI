"""Tests for the FastAPI layer (no Docker, no LLM: the pipeline runner is faked)."""

import time

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.jobs import JobManager
from backend.evidence.report_generator import ReportGenerator
from backend.pipeline import PipelineCancelled
from backend.ranking.engine import RankingEngine
from backend.schemas.evidence import FinalReport
from tests.test_ranking import guide_candidates

EVAL_ID = "b" * 32


def write_report(evaluation_id: str = EVAL_ID) -> FinalReport:
    ranking = RankingEngine().rank(guide_candidates())
    report = FinalReport(evaluation_id=evaluation_id, created_at="2026-01-01T00:00:00+00:00", specification_hash="x",
                         specification={"title": "Demo", "entry_point": "f"}, ranking=ranking,
                         summary={"implementations": 5, "eligible": 3, "rewrite_speedups": {},
                                  "note": "token sk-abcdefghijklmnopqrstuvwx"})
    ReportGenerator().write(report, {"LLM A": "def f():\n    return 1\n"}, {"ranking": ranking})
    return report


def wait(client, job_id, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def fake_runner(options, context):
        context.stage("specification")
        context.log("working")
        if options.requirement == "boom":
            raise RuntimeError("pipeline exploded")
        if options.requirement == "cancel":
            context.cancel_event.set()
            context.stage("oracle")
        return write_report(), None

    app = create_app(JobManager(runner=fake_runner))
    return TestClient(app)


def test_config_and_health(client):
    config = client.get("/api/config").json()
    assert set(config["presets"]) == {"balanced", "speed", "memory", "simplicity"}
    health = client.get("/api/health").json()
    assert {"sandbox", "llm_providers", "bandit"} <= set(health)


def test_validation_errors(client):
    assert client.post("/api/evaluations", json={}).status_code == 400
    assert client.post("/api/evaluations", json={"spec_id": "../../etc/passwd"}).status_code == 400
    assert client.post("/api/evaluations", json={"spec_id": "c" * 32}).status_code == 404
    bad_weights = {"requirement": "x", "ranking": {"weights": {"beauty": 1.0}}}
    assert client.post("/api/evaluations", json=bad_weights).status_code == 400
    assert client.get("/api/evaluations/not-an-id").status_code == 400
    assert client.get(f"/api/evaluations/{EVAL_ID}/reports/..%2Fsecrets").status_code in (400, 404)


def test_job_lifecycle_and_evaluation_endpoints(client):
    job = client.post("/api/evaluations", json={"requirement": "sort a list"}).json()
    done = wait(client, job["job_id"])
    assert done["status"] == "completed" and done["evaluation_id"] == EVAL_ID and "working" in done["logs"]
    assert client.get("/api/jobs").json()[0]["job_id"] == job["job_id"]

    listing = client.get("/api/evaluations").json()
    assert listing[0]["evaluation_id"] == EVAL_ID and listing[0]["recommended"] == "Rewrite B"
    report = client.get(f"/api/evaluations/{EVAL_ID}").json()
    assert "sk-" not in report["summary"]["note"]  # redacted before leaving the server
    assert client.get(f"/api/evaluations/{EVAL_ID}/reports/ranking").status_code == 200
    assert client.get(f"/api/evaluations/{EVAL_ID}/reports/security").status_code == 404


def test_rerank_changes_recommendation(client):
    write_report()
    speed = {"median_runtime_ms": 1, "peak_memory_kb": 0, "sloc": 0, "cyclomatic_complexity": 0}
    ranked = client.post(f"/api/evaluations/{EVAL_ID}/rerank", json={"weights": speed}).json()
    assert ranked["recommended_candidate_id"] == "Rewrite A"
    strict = client.post(f"/api/evaluations/{EVAL_ID}/rerank", json={"minimum_verified_tests": 50}).json()
    assert strict["recommended_candidate_id"] is None
    assert client.post(f"/api/evaluations/{EVAL_ID}/rerank", json={"weights": {"sloc": -1}}).status_code == 400


def test_failed_and_cancelled_jobs(client):
    failed = wait(client, client.post("/api/evaluations", json={"requirement": "boom"}).json()["job_id"])
    assert failed["status"] == "failed" and "exploded" in failed["error"]
    cancelled = wait(client, client.post("/api/evaluations", json={"requirement": "cancel"}).json()["job_id"])
    assert cancelled["status"] == "cancelled"


def test_pipeline_cancelled_is_exception():
    assert issubclass(PipelineCancelled, Exception)
