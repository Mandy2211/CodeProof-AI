"""Pydantic schemas for Module 5: Isolated Code Execution Engine."""

from typing import Any, Literal

from pydantic import BaseModel, Field


ExecutionStatus = Literal[
    "success",
    "runtime_error",
    "syntax_error",
    "timeout",
    "resource_limit",
    "serialization_error",
    "sandbox_error",
]


class ExecutionConfig(BaseModel):
    """Resource limits applied to every sandboxed execution."""

    # Limit on the function / property call itself (enforced inside the container).
    timeout_seconds: float = Field(default=3.0, gt=0, le=30)

    # Extra wall-clock allowance for container start-up and shutdown. The host kills
    # the container after timeout_seconds + startup_grace_seconds, so a slow Docker
    # start does not get reported as a candidate timeout.
    startup_grace_seconds: float = Field(default=10.0, ge=0, le=60)

    memory_limit_mb: int = Field(default=128, ge=64, le=512)

    cpu_limit: float = Field(default=0.5, gt=0, le=2)

    process_limit: int = Field(default=32, ge=8, le=64)


class ExecutionRequest(BaseModel):
    """A single function or property execution request sent to the sandbox worker."""

    source_code: str

    entry_point: str

    inputs: dict[str, Any]

    mode: Literal["function", "property", "profile"] = "function"

    property_code: str | None = None

    # Profile mode only (Module 9).
    repetitions: int | None = Field(default=None, ge=1, le=50)

    warmup: int | None = Field(default=None, ge=0, le=50)


class ExecutionResult(BaseModel):
    """Standardized outcome of one sandboxed execution.

    ``success`` means the code finished executing; it says nothing about correctness.
    """

    status: ExecutionStatus

    output: Any = None

    # Time spent inside the function / property call, measured in the container.
    runtime_ms: float | None = None

    # Host-side wall time including container start-up and shutdown.
    wall_time_ms: float | None = None

    error_type: str | None = None

    error_message: str | None = None

    stdout: str = ""

    input_mutated: bool | None = None

    # Final input state, recorded only when the inputs were mutated (and small enough).
    post_execution_inputs: dict[str, Any] | None = None

    # Profile mode only (Module 9): runtime_ms is then the median sample.
    runtime_samples_ms: list[float] | None = None

    p95_runtime_ms: float | None = None

    peak_memory_kb: float | None = None

    output_digest: str | None = None


class PropertyResult(BaseModel):
    """Outcome of executing one behavioural property against one implementation."""

    property_id: str

    status: Literal["passed", "failed", "error"]

    execution: ExecutionResult


class TestExecutionRecord(BaseModel):
    """Reference, candidate, and property results for a single test input."""

    __test__ = False  # not a pytest test class

    test_id: str

    inputs: dict[str, Any]

    input_validity: str

    reference: ExecutionResult

    candidates: dict[str, ExecutionResult]

    properties: dict[str, list[PropertyResult]] = Field(default_factory=dict)


class ExecutionReport(BaseModel):
    """Full execution evidence for a test suite, consumed by Module 6."""

    specification_hash: str

    sandbox_image: str

    execution_config: ExecutionConfig

    candidate_ids: list[str] = Field(default_factory=list)

    records: list[TestExecutionRecord]

    property_checks_skipped: int = 0
