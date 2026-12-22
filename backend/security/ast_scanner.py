"""Structural security indicators from the AST (suspected findings only)."""

import ast
import re
import uuid

from backend.oracle.validator import _find_disallowed_operations
from backend.schemas.security import ScannerRun, SecurityFinding

_SECRET_NAME = re.compile(r"(mac|hmac|token|signature|digest|password|passwd|secret|api_?key|otp|nonce)", re.I)


def _names(node: ast.AST) -> set[str]:
    found = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            found.add(child.id)
        elif isinstance(child, ast.Attribute):
            found.add(child.attr)
        elif isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Constant) and isinstance(child.slice.value, str):
            found.add(child.slice.value)
    return found


class ASTSecurityScanner:
    name = "ast"

    def __init__(self, timing_sensitive: bool = False):
        # True when the threat model says timing side channels matter for this task.
        self.timing_sensitive = timing_sensitive

    def scan(self, candidate_id: str, source_code: str, allowed_modules: set[str] | None = None) -> tuple[ScannerRun, list[SecurityFinding]]:
        try:
            tree = ast.parse(source_code)
        except SyntaxError as error:
            return ScannerRun(scanner=self.name, status="error", message=f"Syntax error: {error}"), []
        findings: list[SecurityFinding] = []
        for message in _find_disallowed_operations(tree, allowed_modules):
            findings.append(SecurityFinding(
                finding_id=uuid.uuid4().hex, candidate_id=candidate_id, rule_id="AST-DANGEROUS-OP",
                category="dangerous_operation", severity="high", confidence="high", status="suspected",
                description=message, source="ast",
            ))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Compare) or len(node.ops) != 1:
                continue
            if not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                continue
            left, right = node.left, node.comparators[0]
            if any(isinstance(side, ast.Constant) and side.value is None for side in (left, right)):
                continue
            secret_like = {n for n in _names(left) | _names(right) if _SECRET_NAME.search(n)}
            if secret_like:
                findings.append(SecurityFinding(
                    finding_id=uuid.uuid4().hex, candidate_id=candidate_id, rule_id="AST-TIMING-COMPARE",
                    category="non_constant_time_comparison",
                    severity="high" if self.timing_sensitive else "medium", confidence="medium", status="suspected",
                    description=("Secret-like value(s) " + ", ".join(sorted(secret_like)) +
                                 " compared with ==/!=; consider hmac.compare_digest"),
                    source="ast", line_number=getattr(node, "lineno", None), evidence={"cwe": 208},
                ))
        return ScannerRun(scanner=self.name, status="success", message=f"{len(findings)} finding(s)"), findings
