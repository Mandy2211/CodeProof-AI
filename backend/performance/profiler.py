"""Profiles one implementation on one workload inside the sandbox."""

import statistics

from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.schemas.execution import ExecutionResult
from backend.schemas.performance import PerformanceMeasurement, PerformanceWorkload


class PerformanceProfiler:
    def __init__(self, sandbox: DockerSandbox | None = None):
        self.runner = FunctionRunner(sandbox or DockerSandbox())

    @staticmethod
    def to_measurement(workload: PerformanceWorkload, result: ExecutionResult) -> PerformanceMeasurement:
        measurement = PerformanceMeasurement(
            workload_id=workload.workload_id,
            family=workload.family,
            input_size=workload.input_size,
            status=result.status,
            error_type=result.error_type,
            error_message=result.error_message,
        )
        if result.status == "success" and result.runtime_samples_ms:
            samples = result.runtime_samples_ms
            measurement.runtime_samples_ms = [round(s, 6) for s in samples]
            measurement.median_runtime_ms = statistics.median(samples)
            measurement.p95_runtime_ms = result.p95_runtime_ms
            measurement.runtime_std_ms = statistics.pstdev(samples) if len(samples) > 1 else 0.0
            measurement.peak_python_memory_kb = result.peak_memory_kb
        return measurement

    def profile(
        self,
        source_code: str,
        entry_point: str,
        workload: PerformanceWorkload,
        repetitions: int = 7,
        warmup: int = 2,
    ) -> tuple[PerformanceMeasurement, ExecutionResult]:
        result = self.runner.profile(
            source_code, entry_point, workload.inputs, repetitions=repetitions, warmup=warmup
        )
        return self.to_measurement(workload, result), result
