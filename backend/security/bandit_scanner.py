"""Bandit static analysis. Findings are *suspected*: scanner output is not proof of a vulnerability."""

import json
import sys
import uuid
from importlib import metadata

from backend.schemas.security import ScannerRun, SecurityFinding
from backend.security.scanner_utils import run_tool

_SEVERITY = {"low": "low", "medium": "medium", "high": "high", "undefined": "low"}
_CONFIDENCE = {"low": "low", "medium": "medium", "high": "high", "undefined": "low"}


def bandit_version() -> str | None:
    try:
        return metadata.version("bandit")
    except metadata.PackageNotFoundError:
        return None


class BanditScanner:
    name = "bandit"

    def __init__(self, timeout: float = 60.0):
        self.timeout = timeout

    def scan(self, candidate_id: str, source_code: str) -> tuple[ScannerRun, list[SecurityFinding]]:
        version = bandit_version()
        if version is None:
            return ScannerRun(scanner=self.name, status="unavailable", mandatory=True,
                              message="Bandit is not installed (pip install bandit)"), []
        # --ignore-nosec: untrusted generated code must not suppress its own warnings.
        completed, error = run_tool(
            [sys.executable, "-m", "bandit", "-f", "json", "-q", "--ignore-nosec"],
            source_code, timeout=self.timeout,
        )
        if completed is None:
            return ScannerRun(scanner=self.name, status="error", version=version, mandatory=True,
                              message=f"Bandit did not complete: {error}"), []
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ScannerRun(scanner=self.name, status="error", version=version, mandatory=True,
                              message=f"Unparseable Bandit output (exit {completed.returncode})"), []
        if report.get("errors"):
            return ScannerRun(scanner=self.name, status="error", version=version, mandatory=True,
                              message=f"Bandit reported scan errors: {report['errors'][:1]}"), []

        findings = []
        for issue in report.get("results", []):
            cwe = issue.get("issue_cwe") or {}
            findings.append(SecurityFinding(
                finding_id=uuid.uuid4().hex,
                candidate_id=candidate_id,
                rule_id=issue.get("test_id", "B000"),
                category=issue.get("test_name", "bandit"),
                severity=_SEVERITY.get(str(issue.get("issue_severity", "low")).lower(), "low"),
                confidence=_CONFIDENCE.get(str(issue.get("issue_confidence", "low")).lower(), "low"),
                status="suspected",
                description=issue.get("issue_text", ""),
                source="bandit",
                line_number=issue.get("line_number"),
                evidence={"code": issue.get("code"), "cwe": cwe.get("id"), "documentation": issue.get("more_info")},
            ))
        return ScannerRun(scanner=self.name, status="success", version=version, mandatory=True,
                          message=f"{len(findings)} finding(s)"), findings
