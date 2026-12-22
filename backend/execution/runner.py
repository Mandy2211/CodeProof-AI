"""Adapter that runs a function implementation against one set of inputs in the sandbox."""

from typing import Any

from backend.execution.sandbox import DockerSandbox
from backend.schemas.execution import ExecutionRequest, ExecutionResult


class FunctionRunner:
    """Executes `entry_point(**inputs)` from arbitrary source code inside the sandbox."""

    def __init__(self, sandbox: DockerSandbox | None = None):
        self.sandbox = sandbox or DockerSandbox()

    def run(
        self,
        source_code: str,
        entry_point: str,
        inputs: dict[str, Any],
    ) -> ExecutionResult:
        request = ExecutionRequest(
            source_code=source_code,
            entry_point=entry_point,
            inputs=inputs,
            mode="function",
        )
        return self.sandbox.execute(request)

    def profile(
        self,
        source_code: str,
        entry_point: str,
        inputs: dict[str, Any],
        repetitions: int = 7,
        warmup: int = 2,
    ) -> ExecutionResult:
        """Time repeated calls inside the sandbox (runtime samples + peak Python memory)."""
        request = ExecutionRequest(
            source_code=source_code,
            entry_point=entry_point,
            inputs=inputs,
            mode="profile",
            repetitions=repetitions,
            warmup=warmup,
        )
        return self.sandbox.execute(request)
