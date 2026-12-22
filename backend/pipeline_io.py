"""Helpers for loading pipeline artifacts (Modules 1-6) from JSON files."""

import json
from pathlib import Path

from backend.execution.orchestrator import candidates_from_batch
from backend.schemas.adversarial import AdversarialReport, TestEvidence
from backend.schemas.execution import ExecutionReport
from backend.schemas.implementation import ImplementationBatch
from backend.schemas.oracle import OracleBundle
from backend.schemas.specification import SoftwareSpecification
from backend.schemas.test_suite import TestSuite


def load_json(path: Path | str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_specification(path: Path | str) -> SoftwareSpecification:
    data = load_json(path)
    return SoftwareSpecification.model_validate(data.get("specification", data))


def load_oracle(path: Path | str) -> OracleBundle:
    return OracleBundle.model_validate(load_json(path))


def load_test_suite(path: Path | str) -> TestSuite:
    return TestSuite.model_validate(load_json(path))


def load_execution_report(path: Path | str) -> ExecutionReport:
    return ExecutionReport.model_validate(load_json(path))


def load_adversarial_report(path: Path | str) -> AdversarialReport:
    return AdversarialReport.model_validate(load_json(path))


def load_evidence(path: Path | str) -> dict[str, TestEvidence]:
    """Load {test_id: TestEvidence fields} overrides."""
    return {
        test_id: TestEvidence.model_validate(fields)
        for test_id, fields in load_json(path).items()
    }


def parse_candidate_arg(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise ValueError("Use the form ID=path/to/file.py")
    candidate_id, path = value.split("=", 1)
    return candidate_id.strip(), Path(path.strip().strip('"'))


def load_candidates(
    implementations_file: Path | str | None = None,
    candidate_args: list[str] | None = None,
    specification: SoftwareSpecification | None = None,
) -> dict[str, str]:
    """Candidates from a Module 2 ImplementationBatch and/or ID=file.py arguments."""
    candidates: dict[str, str] = {}
    if implementations_file:
        batch = ImplementationBatch.model_validate(load_json(implementations_file))
        candidates.update(candidates_from_batch(batch, specification))
    for value in candidate_args or []:
        candidate_id, path = parse_candidate_arg(value)
        if candidate_id in candidates:
            raise ValueError(f"Duplicate candidate identifier: {candidate_id}")
        candidates[candidate_id] = path.read_text(encoding="utf-8")
    return candidates
