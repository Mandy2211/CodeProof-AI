"""Writes a self-contained, reproducible evaluation directory:

artifacts/evaluations/<evaluation_id>/
  specification.json  manifest.json  final_report.json  counterexamples.json
  candidates/*.py     oracle/reference.py  oracle/oracle.json
  tests/baseline.json tests/security.json
  reports/{execution,correctness,quality,simplification,performance,security,ranking}.json
"""

import json
import re
import uuid
from pathlib import Path
from typing import Any

from backend.evidence.reproducibility import hash_source
from backend.schemas.evidence import FinalReport

EVALUATIONS_DIR = Path("artifacts/evaluations")
FINAL_REPORTS_DIR = Path("artifacts/final_reports")
_ID = re.compile(r"^[0-9a-f]{32}$")


def new_evaluation_id() -> str:
    """Generated internally; never a caller-supplied filesystem path."""
    return uuid.uuid4().hex


def valid_evaluation_id(value: str) -> bool:
    return bool(_ID.fullmatch(value or ""))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)[:80] or "candidate"


def serialize(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): serialize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [serialize(v) for v in value]
    return value


class ReportGenerator:
    def __init__(self, root: Path = EVALUATIONS_DIR, final_dir: Path = FINAL_REPORTS_DIR):
        self.root = Path(root)
        self.final_dir = Path(final_dir)

    def evaluation_dir(self, evaluation_id: str) -> Path:
        if not valid_evaluation_id(evaluation_id):
            raise ValueError("Invalid evaluation id")
        return self.root / evaluation_id

    def write(self, final_report: FinalReport, candidates: dict[str, str], artifacts: dict[str, Any]) -> Path:
        directory = self.evaluation_dir(final_report.evaluation_id)
        manifest: dict[str, str] = {}

        def put(relative: str, content: Any) -> None:
            path = directory / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            text = content if isinstance(content, str) else json.dumps(serialize(content), indent=2, default=str)
            path.write_text(text, encoding="utf-8")
            manifest[relative] = hash_source(text)

        put("specification.json", final_report.specification)
        used: set[str] = set()
        for cid, source in candidates.items():
            name = _safe(cid)
            while name in used:
                name += "_"
            used.add(name)
            put(f"candidates/{name}.py", source)
        oracle = artifacts.get("oracle")
        if oracle is not None:
            put("oracle/reference.py", oracle.reference.source_code)
            put("oracle/oracle.json", oracle)
        if artifacts.get("test_suite") is not None:
            put("tests/baseline.json", artifacts["test_suite"])
        security = artifacts.get("security")
        if security is not None:
            put("tests/security.json", security.security_tests)
        for key, filename in (("execution", "execution"), ("adversarial", "correctness"), ("quality", "quality"),
                              ("simplification", "simplification"), ("performance", "performance"),
                              ("security", "security"), ("ranking", "ranking")):
            if artifacts.get(key) is not None:
                put(f"reports/{filename}.json", artifacts[key])
        put("counterexamples.json", final_report.evidence)

        final_report.artifact_hashes = dict(manifest)
        put("final_report.json", final_report)
        put("manifest.json", {"evaluation_id": final_report.evaluation_id, "files": manifest})

        self.final_dir.mkdir(parents=True, exist_ok=True)
        (self.final_dir / f"{final_report.evaluation_id}.json").write_text(
            final_report.model_dump_json(indent=2), encoding="utf-8")
        return directory
