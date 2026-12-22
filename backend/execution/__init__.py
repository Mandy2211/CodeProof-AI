"""Module 5: Isolated Code Execution Engine."""

from backend.execution.orchestrator import (
    REFERENCE_ID,
    ExecutionOrchestrator,
    candidates_from_batch,
    save_report,
    specification_hash,
)
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError

__all__ = [
    "REFERENCE_ID",
    "DockerSandbox",
    "ExecutionOrchestrator",
    "FunctionRunner",
    "PropertyRunner",
    "SandboxUnavailableError",
    "candidates_from_batch",
    "save_report",
    "specification_hash",
]
