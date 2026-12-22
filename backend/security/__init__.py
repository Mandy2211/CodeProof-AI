"""Module 10: Security Verification."""

import uuid
from pathlib import Path

from backend.schemas.security import SecurityEvaluation

SECURITY_DIR = Path("artifacts/security_reports")


def save_security_report(evaluation: SecurityEvaluation, output_dir: Path = SECURITY_DIR) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(evaluation.model_dump_json(indent=2), encoding="utf-8")
    return path
