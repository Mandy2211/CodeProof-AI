"""Static validation of a rewrite: syntax, public interface and dependencies."""

import ast

from backend.oracle.validator import _find_disallowed_operations
from backend.schemas.specification import SoftwareSpecification


def _entry(tree: ast.Module, name: str):
    return next(
        (
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
        ),
        None,
    )


def _signature(node) -> str:
    """Interface fingerprint: parameter names, kinds and defaults (annotations ignored)."""
    args = node.args
    return repr((
        type(node).__name__,
        [a.arg for a in args.posonlyargs],
        [a.arg for a in args.args],
        args.vararg.arg if args.vararg else None,
        [a.arg for a in args.kwonlyargs],
        args.kwarg.arg if args.kwarg else None,
        [ast.dump(d) for d in args.defaults],
        [ast.dump(d) if d is not None else None for d in args.kw_defaults],
    ))


def _import_roots(tree: ast.AST) -> set[str]:
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


class RewriteValidator:
    """Rejects rewrites that change the public interface or add dependencies."""

    def validate(
        self,
        original_code: str,
        rewritten_code: str,
        specification: SoftwareSpecification,
    ) -> list[str]:
        """Return a list of problems (empty = valid)."""
        try:
            new_tree = ast.parse(rewritten_code)
        except SyntaxError as error:
            return [f"Syntax error: {error.msg} (line {error.lineno})"]
        original_tree = ast.parse(original_code)

        entry_point = specification.entry_point
        errors: list[str] = []
        new_entry, old_entry = _entry(new_tree, entry_point), _entry(original_tree, entry_point)
        if new_entry is None:
            errors.append(f"Entry point '{entry_point}' is not defined at module level")
        elif old_entry is not None and _signature(new_entry) != _signature(old_entry):
            errors.append("Public function signature changed (names, kinds, defaults or async)")

        allowed = _import_roots(original_tree) | {
            dep.split(".")[0] for dep in specification.allowed_dependencies
        }
        added = sorted(_import_roots(new_tree) - allowed)
        if added:
            errors.append(f"Introduces unauthorized dependencies: {added}")

        new_findings = set(_find_disallowed_operations(new_tree)) - set(
            _find_disallowed_operations(original_tree)
        )
        if new_findings:
            errors.append(f"Introduces disallowed operations: {sorted(new_findings)}")
        return errors
