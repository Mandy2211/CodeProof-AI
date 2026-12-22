"""Optional Semgrep scan using LOCAL, trusted rules only (never downloaded per evaluation)."""

import json
import shutil
import uuid
from pathlib import Path

from backend.schemas.security import ScannerRun, SecurityFinding
from backend.security.scanner_utils import run_tool

DEFAULT_RULES_DIR = Path(__file__).resolve().parent.parent.parent / "security_rules"
_SEVERITY = {"INFO": "low", "WARNING": "medium", "ERROR": "high"}


class SemgrepScanner:
    name = "semgrep"

    def __init__(self, rules_dir: Path | None = None, timeout: float = 120.0):
        self.rules_dir = Path(rules_dir) if rules_dir else DEFAULT_RULES_DIR
        self.timeout = timeout

    def scan(self, candidate_id: str, source_code: str) -> tuple[ScannerRun, list[SecurityFinding]]:
        executable = shutil.which("semgrep")
        if executable is None:
            return ScannerRun(scanner=self.name, status="unavailable", message="semgrep not installed (optional)"), []
        if not self.rules_dir.is_dir() or not any(self.rules_dir.glob("*.y*ml")):
            return ScannerRun(scanner=self.name, status="skipped",
                              message=f"No local rules in {self.rules_dir} (rules are never downloaded)"), []
        completed, error = run_tool(
            [executable, "scan", "--config", str(self.rules_dir), "--json", "--metrics", "off", "--quiet"],
            source_code, timeout=self.timeout,
        )
        if completed is None:
            return ScannerRun(scanner=self.name, status="error", message=error), []
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ScannerRun(scanner=self.name, status="error", message="Unparseable semgrep output"), []
        findings = [
            SecurityFinding(
                finding_id=uuid.uuid4().hex, candidate_id=candidate_id,
                rule_id=item.get("check_id", "semgrep"), category="semgrep_rule",
                severity=_SEVERITY.get(item.get("extra", {}).get("severity", "WARNING"), "medium"),
                confidence="medium", status="suspected",
                description=item.get("extra", {}).get("message", ""), source="semgrep",
                line_number=item.get("start", {}).get("line"),
            )
            for item in report.get("results", [])
        ]
        return ScannerRun(scanner=self.name, status="success", message=f"{len(findings)} finding(s)"), findings
