"""Module 6: Differential & Adaptive Adversarial Testing."""

import uuid
from pathlib import Path

from backend.adversarial.comparator import OutputComparator, suggest_policy
from backend.adversarial.corroborator import EvidenceBuilder, OracleCorroborator
from backend.adversarial.differential import DifferentialTester
from backend.adversarial.engine import AdaptiveTestingEngine
from backend.adversarial.metrics import calculate_metrics
from backend.adversarial.minimizer import CounterexampleMinimizer
from backend.adversarial.mutator import InputMutator
from backend.adversarial.targeted_generator import TargetedGenerator
from backend.schemas.adversarial import AdversarialReport


def save_adversarial_report(
    report: AdversarialReport,
    output_dir: Path = Path("artifacts/adversarial_reports"),
) -> Path:
    """Persist an AdversarialReport as JSON and return its path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path


__all__ = [
    "AdaptiveTestingEngine",
    "CounterexampleMinimizer",
    "DifferentialTester",
    "EvidenceBuilder",
    "InputMutator",
    "OracleCorroborator",
    "OutputComparator",
    "TargetedGenerator",
    "calculate_metrics",
    "save_adversarial_report",
    "suggest_policy",
]
