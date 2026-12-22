"""Static AST and structural interface validation for Module 3 oracle artifacts."""

import ast
from typing import Any


_FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
    "open",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "input",
}
_FORBIDDEN_MODULES = {
    "os",
    "sys",
    "subprocess",
    "socket",
    "http",
    "urllib",
    "requests",
    "shutil",
    "pathlib",
    "importlib",
    "ctypes",
    "multiprocessing",
    "pickle",
    "tempfile",
}


def _find_disallowed_operations(
    tree: ast.AST,
    allowed_modules: set[str] | None = None,
) -> list[str]:
    allowed = allowed_modules or set()
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in _FORBIDDEN_MODULES and root not in allowed:
                    findings.append(f"Forbidden module import '{root}'")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in _FORBIDDEN_MODULES and root not in allowed:
                findings.append(f"Forbidden module import '{root}'")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALLS:
                findings.append(f"Forbidden call '{node.func.id}()'")
    return findings


class OracleValidator:
    """Validates syntactic and interface correctness of oracle references and properties."""

    def validate_reference(self, reference: Any, specification: Any) -> list[str]:
        """Validate reference code syntax, entry point existence, and parameter signature."""
        errors: list[str] = []

        try:
            tree = ast.parse(reference.source_code)
        except SyntaxError as error:
            return [f"Reference syntax error: {error}"]

        functions = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }

        entry_point = specification.entry_point
        if entry_point not in functions:
            errors.append(f"Missing entry point: {entry_point}")
            return errors

        function = functions[entry_point]
        actual_parameters = [arg.arg for arg in function.args.args]
        expected_parameters = [parameter.name for parameter in specification.parameters]

        if actual_parameters != expected_parameters:
            errors.append(
                "Reference parameter mismatch: "
                f"expected {expected_parameters}, "
                f"received {actual_parameters}"
            )

        if (
            function.args.posonlyargs
            or function.args.kwonlyargs
            or function.args.vararg
            or function.args.kwarg
        ):
            errors.append("Unsupported function signature")

        allowed_deps = {
            dep.split(".")[0]
            for dep in getattr(specification, "allowed_dependencies", [])
        }
        disallowed = _find_disallowed_operations(tree, allowed_modules=allowed_deps)
        if disallowed:
            errors.extend(f"Reference {item}" for item in disallowed)

        return errors

    def validate_property(self, prop: Any) -> list[str]:
        """Validate that an OracleProperty defines `def check(candidate, inputs):` safely."""
        try:
            tree = ast.parse(prop.assertion_code)
        except SyntaxError as error:
            return [f"{prop.property_id}: Invalid syntax: {error}"]

        functions = [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "check"
        ]

        if len(functions) != 1:
            return [f"{prop.property_id}: Expected exactly one check function"]

        function = functions[0]
        parameters = [arg.arg for arg in function.args.args]
        if (
            parameters != ["candidate", "inputs"]
            or function.args.posonlyargs
            or function.args.kwonlyargs
            or function.args.vararg
            or function.args.kwarg
        ):
            return [f"{prop.property_id}: Invalid check function signature"]

        disallowed = _find_disallowed_operations(tree)
        if disallowed:
            return [f"{prop.property_id}: {item}" for item in disallowed]

        return []

    def validate_properties(self, properties: list[Any]) -> list[str]:
        """Validate a collection of OracleProperty definitions."""
        errors: list[str] = []
        seen_ids: set[str] = set()

        if not properties:
            errors.append("No properties generated")

        for prop in properties:
            if prop.property_id in seen_ids:
                errors.append(f"Duplicate property: {prop.property_id}")
            seen_ids.add(prop.property_id)
            errors.extend(self.validate_property(prop))

        return errors
