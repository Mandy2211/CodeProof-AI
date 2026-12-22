"""Ruff static diagnostics (analysis only: fixes are never applied here)."""

import json
import subprocess
import sys

from backend.schemas.quality import QualityIssue


# F: pyflakes, E9: syntax/runtime errors, SIM: simplifications, C4: comprehensions,
# RET: return statements, B: bug-prone patterns.
DEFAULT_RULES = "F,E9,SIM,C4,RET,B"


class RuffAnalyzer:
    """Runs Ruff on source code passed through stdin. Never writes files."""

    def __init__(self, rules: str = DEFAULT_RULES, timeout: float = 30.0):
        self.rules = rules
        self.timeout = timeout
        self.last_status = "skipped"
        self.last_error: str | None = None

    def command(self) -> list[str]:
        # `python -m ruff` uses the ruff installed in the active environment.
        return [
            sys.executable, "-m", "ruff", "check",
            "--isolated",
            "--no-cache",
            "--output-format", "json",
            "--select", self.rules,
            "--stdin-filename", "candidate.py",
            "-",
        ]

    def analyze(self, source_code: str) -> list[QualityIssue]:
        self.last_error = None
        try:
            process = subprocess.run(
                self.command(),
                input=source_code,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=self.timeout,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            self.last_status = "error"
            self.last_error = f"{type(error).__name__}: {error}"
            return []

        # Exit code 0 = clean, 1 = issues found; anything else is a ruff failure.
        if process.returncode not in (0, 1):
            stderr = process.stderr.strip()
            self.last_status = "unavailable" if "No module named" in stderr else "error"
            self.last_error = stderr[:500]
            return []

        try:
            findings = json.loads(process.stdout or "[]")
        except json.JSONDecodeError as error:
            self.last_status = "error"
            self.last_error = f"Invalid ruff output: {error}"
            return []

        self.last_status = "success"
        return [
            QualityIssue(
                source="ruff",
                code=finding.get("code") or "ruff",
                message=finding.get("message", ""),
                line=(finding.get("location") or {}).get("row"),
                column=(finding.get("location") or {}).get("column"),
                fixable=finding.get("fix") is not None,
            )
            for finding in findings
        ]
