"""Background evaluation jobs: one at a time (the sandbox is the bottleneck), with
progress, bounded logs, cooperative cancellation and on-disk persistence."""

import json
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.pipeline import STAGES, PipelineCancelled, PipelineContext, PipelineOptions, run_pipeline

JOBS_DIR = Path("artifacts/jobs")
MAX_LOG_LINES = 400


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Job:
    def __init__(self, job_id: str, title: str, options: PipelineOptions):
        self.job_id = job_id
        self.title = title
        self.options = options
        self.status = "queued"
        self.stage = None
        self.stage_label = "Queued"
        self.progress = 0.0
        self.logs: list[str] = []
        self.evaluation_id: str | None = None
        self.error: str | None = None
        self.created_at = _now()
        self.finished_at: str | None = None
        self.cancel_event = threading.Event()
        self.lock = threading.Lock()

    def to_dict(self, include_logs: bool = True) -> dict[str, Any]:
        with self.lock:
            data = {
                "job_id": self.job_id, "title": self.title, "status": self.status, "stage": self.stage,
                "stage_label": self.stage_label, "progress": round(self.progress, 3),
                "evaluation_id": self.evaluation_id, "error": self.error, "created_at": self.created_at,
                "finished_at": self.finished_at, "stages": [{"key": k, "label": l} for k, l, _ in STAGES],
            }
            if include_logs:
                data["logs"] = list(self.logs)
        return data


class JobManager:
    def __init__(self, jobs_dir: Path = JOBS_DIR, runner=run_pipeline):
        self.jobs_dir = Path(jobs_dir)
        self.runner = runner
        self.jobs: dict[str, Job] = {}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codeproof-job")
        self._load_finished()

    def _load_finished(self) -> None:
        if not self.jobs_dir.is_dir():
            return
        for path in self.jobs_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            job = Job(data["job_id"], data.get("title", ""), PipelineOptions())
            job.status = data["status"] if data["status"] in ("completed", "failed", "cancelled") else "failed"
            if data["status"] in ("queued", "running"):
                job.error = "Server restarted while the job was running"
            else:
                job.error = data.get("error")
            job.stage_label = data.get("stage_label", "")
            job.progress = data.get("progress", 0.0)
            job.evaluation_id = data.get("evaluation_id")
            job.created_at = data.get("created_at", job.created_at)
            job.finished_at = data.get("finished_at")
            job.logs = data.get("logs", [])
            self.jobs[job.job_id] = job

    def _persist(self, job: Job) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        (self.jobs_dir / f"{job.job_id}.json").write_text(json.dumps(job.to_dict(), indent=2), encoding="utf-8")

    def submit(self, title: str, options: PipelineOptions) -> Job:
        job = Job(uuid.uuid4().hex, title, options)
        self.jobs[job.job_id] = job
        self._persist(job)
        self.executor.submit(self._run, job)
        return job

    def cancel(self, job_id: str) -> Job | None:
        job = self.jobs.get(job_id)
        if job is not None and job.status in ("queued", "running"):
            job.cancel_event.set()
            self._log(job, "Cancellation requested (takes effect at the next stage)")
        return job

    def _log(self, job: Job, message: str) -> None:
        with job.lock:
            job.logs.append(message)
            if len(job.logs) > MAX_LOG_LINES:
                del job.logs[: len(job.logs) - MAX_LOG_LINES]

    def _run(self, job: Job) -> None:
        if job.cancel_event.is_set():
            job.status, job.finished_at = "cancelled", _now()
            self._persist(job)
            return
        job.status = "running"

        def on_progress(stage: str, label: str, fraction: float) -> None:
            with job.lock:
                job.stage, job.stage_label, job.progress = stage, label, fraction
            self._persist(job)

        context = PipelineContext(on_progress=on_progress, on_log=lambda m: self._log(job, m),
                                  cancel_event=job.cancel_event)
        try:
            report, _ = self.runner(job.options, context)
            job.evaluation_id = report.evaluation_id
            job.status, job.progress, job.stage_label = "completed", 1.0, "Complete"
        except PipelineCancelled:
            job.status, job.stage_label = "cancelled", "Cancelled"
        except Exception as error:  # surfaced to the UI
            job.status, job.error = "failed", f"{type(error).__name__}: {error}"
            self._log(job, traceback.format_exc(limit=3))
        finally:
            job.finished_at = _now()
            self._persist(job)

    def list(self) -> list[dict[str, Any]]:
        return sorted((job.to_dict(include_logs=False) for job in self.jobs.values()),
                      key=lambda d: d["created_at"], reverse=True)
