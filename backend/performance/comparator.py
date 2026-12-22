"""Speedup / runtime / memory comparison on identical workloads."""

import statistics

from backend.performance.complexity_estimator import NOISE_FLOOR_MS
from backend.schemas.performance import (
    PerformanceComparison,
    PerformanceReport,
    WorkloadComparison,
)


def _pct_reduction(old: float | None, new: float | None) -> float | None:
    if old is None or new is None or old <= 0:
        return None
    return round((old - new) / old * 100, 1)


def _below_resolution(runtime_ms: float | None) -> bool:
    return runtime_ms is not None and runtime_ms < NOISE_FLOOR_MS


def compare_performance(baseline: PerformanceReport, other: PerformanceReport) -> PerformanceComparison:
    """Failed workloads are reported, never silently dropped: a timeout is a regression,
    not a missing data point that makes an implementation look faster."""
    baseline_map = {m.workload_id: m for m in baseline.measurements}
    comparison = PerformanceComparison(baseline_id=baseline.implementation_id, other_id=other.implementation_id)

    for new in other.measurements:
        old = baseline_map.get(new.workload_id)
        if old is None:
            continue
        row = WorkloadComparison(workload_id=new.workload_id, family=new.family, input_size=new.input_size)
        if old.status == "success" and new.status == "success":
            row.baseline_runtime_ms = old.median_runtime_ms
            row.other_runtime_ms = new.median_runtime_ms
            if _below_resolution(old.median_runtime_ms) and _below_resolution(new.median_runtime_ms):
                # Timer jitter dominates: a ratio of two near-zero numbers is not a speedup.
                row.note = f"both below timing resolution (<{NOISE_FLOOR_MS} ms)"
                comparison.below_resolution += 1
            elif old.median_runtime_ms and new.median_runtime_ms:
                row.speedup = round(old.median_runtime_ms / new.median_runtime_ms, 3)
                row.runtime_reduction_pct = _pct_reduction(old.median_runtime_ms, new.median_runtime_ms)
            row.memory_reduction_pct = _pct_reduction(old.peak_python_memory_kb, new.peak_python_memory_kb)
        elif old.status == "success":
            row.note = f"{other.implementation_id} failed: {new.status}"
            comparison.regressions.append(f"{new.workload_id}: {new.status}")
        elif new.status == "success":
            row.note = f"{baseline.implementation_id} failed ({old.status}); {other.implementation_id} succeeded"
        else:
            row.note = f"both failed ({old.status} / {new.status})"
        comparison.workloads.append(row)

    speedups = [w.speedup for w in comparison.workloads if w.speedup is not None]
    memory = [w.memory_reduction_pct for w in comparison.workloads if w.memory_reduction_pct is not None]
    if speedups:
        comparison.median_speedup = round(statistics.median(speedups), 3)
        largest = max(w.input_size for w in comparison.workloads if w.speedup is not None)
        at_largest = [w.speedup for w in comparison.workloads if w.speedup is not None and w.input_size == largest]
        comparison.largest_size_speedup = round(statistics.median(at_largest), 3)
    if memory:
        comparison.median_memory_reduction_pct = round(statistics.median(memory), 1)
    return comparison
