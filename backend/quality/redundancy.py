"""Custom AST-based detection of redundant or verbose patterns.

Findings are *potential* simplifications, not guaranteed semantic equivalences:
for example, evaluating a condition may have side effects that cannot be removed.
"""

import ast
from collections import defaultdict

from backend.schemas.quality import QualityIssue


MIN_DUPLICATE_NODES = 12
_STATEMENT_LISTS = ("body", "orelse", "finalbody")
_COMPOUND = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)


def _bool_constant(node: ast.AST | None) -> bool | None:
    if isinstance(node, ast.Constant) and type(node.value) is bool:
        return node.value
    return None


def _returns_bool(statements: list[ast.stmt]) -> bool | None:
    if len(statements) == 1 and isinstance(statements[0], ast.Return):
        return _bool_constant(statements[0].value)
    return None


def _size(node: ast.AST) -> int:
    return sum(1 for _ in ast.walk(node))


class RedundancyAnalyzer:
    """Detects verbose structures that a simpler construct could express."""

    def _issue(self, code: str, message: str, node: ast.AST) -> QualityIssue:
        return QualityIssue(
            source="redundancy",
            code=code,
            message=message,
            line=getattr(node, "lineno", None),
            column=(getattr(node, "col_offset", -1) + 1) or None,
        )

    def _statement_lists(self, tree: ast.AST):
        for node in ast.walk(tree):
            for field in _STATEMENT_LISTS:
                statements = getattr(node, field, None)
                if isinstance(statements, list) and statements and isinstance(statements[0], ast.stmt):
                    yield statements
            if isinstance(node, ast.Try):
                for handler in node.handlers:
                    yield handler.body

    def analyze(self, source_code: str) -> list[QualityIssue]:
        tree = ast.parse(source_code)
        issues: list[QualityIssue] = []
        duplicates: dict[str, list[ast.AST]] = defaultdict(list)

        for node in ast.walk(tree):
            if isinstance(node, ast.If):
                first, second = _returns_bool(node.body), _returns_bool(node.orelse)
                if first is not None and second is not None and first != second:
                    issues.append(self._issue(
                        "RED001",
                        "if/else returning True/False can return the condition directly",
                        node,
                    ))
                if node.orelse and ast.dump(ast.Module(node.body, [])) == ast.dump(
                    ast.Module(node.orelse, [])
                ):
                    issues.append(self._issue(
                        "RED003", "if and else branches are identical", node
                    ))

            elif isinstance(node, ast.IfExp):
                if ast.dump(node.body) == ast.dump(node.orelse):
                    issues.append(self._issue(
                        "RED003", "Conditional expression has identical branches", node
                    ))

            elif isinstance(node, ast.Compare):
                for operator, operand in zip(node.ops, node.comparators):
                    if isinstance(operator, (ast.Eq, ast.NotEq)) and _bool_constant(operand) is not None:
                        issues.append(self._issue(
                            "RED005",
                            "Comparison to a boolean literal; use the value directly",
                            node,
                        ))
                        break

            if isinstance(node, _COMPOUND) and _size(node) >= MIN_DUPLICATE_NODES:
                duplicates[ast.dump(node)].append(node)

        for statements in self._statement_lists(tree):
            for current, following in zip(statements, statements[1:]):
                # if cond: return True / return False (no else)
                if (
                    isinstance(current, ast.If)
                    and not current.orelse
                    and isinstance(following, ast.Return)
                ):
                    first = _returns_bool(current.body)
                    second = _bool_constant(following.value)
                    if first is not None and second is not None and first != second:
                        issues.append(self._issue(
                            "RED001",
                            "if-return-bool followed by the opposite return can return the condition",
                            current,
                        ))

                # x = expr; return x
                if (
                    isinstance(current, ast.Assign)
                    and len(current.targets) == 1
                    and isinstance(current.targets[0], ast.Name)
                    and isinstance(following, ast.Return)
                    and isinstance(following.value, ast.Name)
                    and following.value.id == current.targets[0].id
                ):
                    issues.append(self._issue(
                        "RED002",
                        f"Variable '{following.value.id}' is assigned and immediately returned",
                        current,
                    ))

        # Report outermost duplicates only: blocks inside a reported duplicate are implied.
        covered: set[int] = set()
        groups = sorted(
            (nodes for nodes in duplicates.values() if len(nodes) > 1),
            key=lambda nodes: -_size(nodes[0]),
        )
        for nodes in groups:
            if all(id(node) in covered for node in nodes):
                continue
            for node in nodes:
                covered.update(id(inner) for inner in ast.walk(node))
            lines = ", ".join(str(node.lineno) for node in nodes)
            issues.append(self._issue(
                "RED004",
                f"Structurally identical code block repeated {len(nodes)} times (lines {lines})",
                nodes[1],
            ))

        issues.sort(key=lambda issue: (issue.line or 0, issue.code))
        return issues
