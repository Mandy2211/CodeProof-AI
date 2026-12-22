"""Shared test doubles. The fake sandbox runs the REAL worker logic in-process, so it
must only ever execute trusted fixture code (never generated code)."""

import importlib.util
from pathlib import Path

from backend.schemas.execution import ExecutionConfig, ExecutionResult


ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("fake_sandbox_worker", ROOT / "sandbox" / "worker.py")
worker = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worker)


class FakeSandbox:
    image = "fake-sandbox"

    def __init__(self, overrides=None):
        """overrides: callable(request) -> ExecutionResult | None, to simulate failures."""
        self.config = ExecutionConfig()
        self.calls = 0
        self.overrides = overrides

    def execute(self, request):
        self.calls += 1
        if self.overrides is not None:
            forced = self.overrides(request)
            if forced is not None:
                return forced
        data = request.model_dump()
        data["timeout_seconds"] = None
        run = worker.profile if request.mode == "profile" else worker.execute
        return ExecutionResult.model_validate(run(data))


class FakeLLMClient:
    model = "fake/model"
    last_model_used = "fake/model"

    def __init__(self, response):
        self.response = response
        self.prompts = []

    def generate_json(self, system_prompt, user_prompt):
        self.prompts.append(user_prompt)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response
