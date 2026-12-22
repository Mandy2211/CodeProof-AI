"""Executes Module 3 behavioural properties `check(candidate, inputs) -> bool` in the sandbox."""

from typing import Any

from backend.execution.sandbox import DockerSandbox
from backend.schemas.execution import ExecutionRequest, PropertyResult
from backend.schemas.oracle import OracleProperty


class PropertyRunner:
    """Runs one OracleProperty against one implementation for one input."""

    def __init__(self, sandbox: DockerSandbox | None = None):
        self.sandbox = sandbox or DockerSandbox()

    def run(
        self,
        source_code: str,
        entry_point: str,
        inputs: dict[str, Any],
        prop: OracleProperty,
    ) -> PropertyResult:
        request = ExecutionRequest(
            source_code=source_code,
            entry_point=entry_point,
            inputs=inputs,
            mode="property",
            property_code=prop.assertion_code,
        )
        execution = self.sandbox.execute(request)

        if execution.status != "success":
            status = "error"
        elif execution.output is True:
            status = "passed"
        elif execution.output is False:
            status = "failed"
        else:
            status = "error"

        return PropertyResult(
            property_id=prop.property_id,
            status=status,
            execution=execution,
        )
