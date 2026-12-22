"""Module 9: Runtime & Memory Performance Analysis."""

import uuid
from pathlib import Path

from backend.performance.comparator import compare_performance
from backend.performance.complexity_estimator import ComplexityEstimator
from backend.performance.engine import PROFILING_CONFIG, Implementation, PerformanceEngine
from backend.performance.input_scaler import DynamicInputScaler, UnsupportedWorkload
from backend.performance.profiler import PerformanceProfiler
from backend.schemas.performance import PerformanceEvaluation


def save_performance_report(
    evaluation: PerformanceEvaluation,
    output_dir: Path = Path("artifacts/performance_reports"),
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(evaluation.model_dump_json(indent=2), encoding="utf-8")
    return path


__all__ = [
    "PROFILING_CONFIG",
    "ComplexityEstimator",
    "DynamicInputScaler",
    "Implementation",
    "PerformanceEngine",
    "PerformanceProfiler",
    "UnsupportedWorkload",
    "compare_performance",
    "save_performance_report",
]
