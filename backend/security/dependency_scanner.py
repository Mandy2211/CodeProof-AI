"""Dependency vulnerability audit for the candidate's OWN third-party imports.

Never audits the CodeProof environment as a whole, never installs anything the candidate
asks for. Versions are resolved from the trusted local environment into a pinned
manifest that pip-audit checks; if a version cannot be established the audit is
reported as unavailable instead of guessed.
"""

import ast
import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from importlib import metadata
from pathlib import Path

from backend.schemas.security import ScannerRun, SecurityFinding
from backend.security.scanner_utils import scrubbed_env


def third_party_imports(source_code: str) -> set[str]:
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return set()
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    return {root for root in roots if root not in sys.stdlib_module_names}


def resolve_distribution(import_name: str) -> tuple[str, str] | None:
    for dist in metadata.packages_distributions().get(import_name, []):
        try:
            return dist, metadata.version(dist)
        except metadata.PackageNotFoundError:
            continue
    return None


class DependencyScanner:
    name = "pip-audit"

    def __init__(self, timeout: float = 120.0, run_audit: bool = True):
        self.timeout = timeout
        self.run_audit = run_audit

    def scan(self, candidate_id: str, source_code: str, allowed_dependencies: list[str]) -> tuple[ScannerRun, list[SecurityFinding]]:
        imports = third_party_imports(source_code)
        if not imports:
            return ScannerRun(scanner=self.name, status="not_applicable",
                              message="Standard library only; nothing to audit"), []
        allowed = {dep.lower().split("==")[0].strip() for dep in allowed_dependencies}
        findings: list[SecurityFinding] = []
        pinned: dict[str, str] = {}
        unresolved: list[str] = []
        for name in sorted(imports):
            if name.lower() not in allowed:
                findings.append(SecurityFinding(
                    finding_id=uuid.uuid4().hex, candidate_id=candidate_id, rule_id="DEP-UNDECLARED",
                    category="undeclared_dependency", severity="medium", confidence="high", status="suspected",
                    description=f"Imports '{name}', which is not in the specification's allowed dependencies",
                    source="dependency_audit", evidence={"import": name},
                ))
                continue
            resolved = resolve_distribution(name)
            if resolved is None:
                unresolved.append(name)
            else:
                pinned[resolved[0]] = resolved[1]

        if not pinned:
            message = "No allowed dependency with an established version"
            if unresolved:
                message += f" (unresolved: {', '.join(unresolved)})"
            return ScannerRun(scanner=self.name, status="unavailable" if unresolved else "not_applicable",
                              message=message), findings
        if not self.run_audit:
            return ScannerRun(scanner=self.name, status="skipped", message="Audit disabled"), findings
        try:
            version = metadata.version("pip-audit")
        except metadata.PackageNotFoundError:
            return ScannerRun(scanner=self.name, status="unavailable",
                              message="pip-audit not installed (optional)"), findings

        workdir = tempfile.mkdtemp(prefix="codeproof_audit_")
        try:
            manifest = Path(workdir, "requirements.txt")
            manifest.write_text("".join(f"{d}=={v}\n" for d, v in sorted(pinned.items())), encoding="utf-8")
            try:
                completed = subprocess.run(
                    [sys.executable, "-m", "pip_audit", "-r", str(manifest), "-f", "json",
                     "--no-deps", "--disable-pip", "--progress-spinner", "off"],
                    capture_output=True, text=True, timeout=self.timeout, env=scrubbed_env(),
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                return ScannerRun(scanner=self.name, status="error", version=version, message=str(error)), findings
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError:
            return ScannerRun(scanner=self.name, status="error", version=version,
                              message=(completed.stderr or "unparseable output").strip()[:300]), findings
        for dep in report.get("dependencies", []):
            for vuln in dep.get("vulns", []):
                findings.append(SecurityFinding(
                    finding_id=uuid.uuid4().hex, candidate_id=candidate_id, rule_id=vuln.get("id", "advisory"),
                    category="known_vulnerable_dependency", severity="high", confidence="high", status="suspected",
                    description=f"{dep.get('name')} {dep.get('version')}: {vuln.get('description', '')[:300]}",
                    source="dependency_audit",
                    evidence={"dependency": dep.get("name"), "version": dep.get("version"),
                              "fix_versions": vuln.get("fix_versions", []), "aliases": vuln.get("aliases", [])},
                ))
        return ScannerRun(scanner=self.name, status="success", version=version,
                          message=f"Audited {len(pinned)} pinned dependenc(ies)"), findings
