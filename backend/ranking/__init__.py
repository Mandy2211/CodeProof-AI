"""Module 11: eligibility gates, Pareto optimization and explainable recommendations."""

import uuid
from pathlib import Path

from backend.schemas.ranking import RankingReport

RANKING_DIR = Path("artifacts/ranking_reports")


def save_ranking_report(report: RankingReport, output_dir: Path = RANKING_DIR) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{uuid.uuid4().hex}.json"
    path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return path
