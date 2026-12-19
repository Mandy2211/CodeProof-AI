"""Utilities for extracting and statically inspecting generated Python code."""

import ast
import io
import json
import re
import tokenize
from dataclasses import dataclass, field


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

_IGNORED_TOKEN_TYPES = {
    tokenize.NL,
    tokenize.NEWLINE,
    tokenize.INDENT,
    tokenize.DEDENT,
    tokenize.COMMENT,
    tokenize.ENCODING,
    tokenize.ENDMARKER,
}


@dataclass
class CodeAnalysisResult:
    """Deterministic AST and structural metadata for a candidate Python snippet."""

    syntax_valid: bool
    syntax_error: str | None = None
    entry_point_present: bool = False
    defined_functions: list[str] = field(default_factory=list)
    entry_point_parameters: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    sloc: int = 0


def extract_python_code(raw: str, entry_point: str | None = None) -> str:
    """Extract clean Python source code from raw LLM output."""
    cleaned = _THINK_RE.sub("", raw).strip()
    if not cleaned:
        return ""

    # Handle models that wrap code inside a JSON object like {"code": "..."}
    if cleaned.startswith("{"):
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and isinstance(parsed.get("code"), str):
                cleaned = parsed["code"].strip()
        except json.JSONDecodeError:
            pass

    fenced_blocks = [block.strip() for block in _FENCE_RE.findall(cleaned) if block.strip()]
    if fenced_blocks:
        if entry_point:
            matching = [
                block
                for block in fenced_blocks
                if re.search(rf"\bdef\s+{re.escape(entry_point)}\b", block)
            ]
            if matching:
                return max(matching, key=len)
        return max(fenced_blocks, key=len)

    return cleaned


def count_sloc(code: str) -> int:
    """Count non-blank, non-comment source lines of Python code."""
    if not code.strip():
        return 0

    code_lines: set[int] = set()
    try:
        tokens = tokenize.generate_tokens(io.StringIO(code).readline)
        for tok in tokens:
            if tok.type not in _IGNORED_TOKEN_TYPES and tok.string.strip():
                start_line, end_line = tok.start[0], tok.end[0]
                for line_no in range(start_line, end_line + 1):
                    code_lines.add(line_no)
        return len(code_lines)
    except (tokenize.TokenError, IndentationError):
        return sum(
            1
            for line in code.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )


def _extract_function_params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[str]:
    args = node.args
    names = [arg.arg for arg in args.posonlyargs]
    names.extend(arg.arg for arg in args.args)
    if args.vararg:
        names.append(f"*{args.vararg.arg}")
    names.extend(arg.arg for arg in args.kwonlyargs)
    if args.kwarg:
        names.append(f"**{args.kwarg.arg}")
    return names


def analyze_python_code(
    code: str,
    expected_entry_point: str,
    expected_parameters: list[str] | None = None,
    allowed_dependencies: list[str] | None = None,
) -> CodeAnalysisResult:
    """Parse candidate Python code with AST and verify entry point, signature, and imports."""
    if not code.strip():
        return CodeAnalysisResult(
            syntax_valid=False,
            syntax_error="Generated code is empty",
        )

    sloc = count_sloc(code)

    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return CodeAnalysisResult(
            syntax_valid=False,
            syntax_error=f"{exc.msg} (line {exc.lineno})",
            sloc=sloc,
        )

    defined_functions: list[str] = []
    entry_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    imports_set: set[str] = set()

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            defined_functions.append(node.name)
            if node.name == expected_entry_point:
                entry_node = node

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports_set.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports_set.add(node.module.split(".")[0])

    warnings: list[str] = []
    entry_point_present = entry_node is not None
    entry_params: list[str] = []

    if entry_node is not None:
        entry_params = _extract_function_params(entry_node)
        if expected_parameters is not None:
            actual_positional = [
                p for p in entry_params if not p.startswith("*")
            ]
            if actual_positional != expected_parameters:
                warnings.append(
                    f"Parameter mismatch: expected {expected_parameters}, got {entry_params}"
                )
    else:
        warnings.append(f"Expected entry_point '{expected_entry_point}' was not defined")

    if allowed_dependencies is not None:
        # Note unexpected top-level imports when allowed_dependencies was explicitly constrained
        allowed_roots = {dep.split(".")[0] for dep in allowed_dependencies}
        if allowed_dependencies and imports_set - allowed_roots:
            extra = sorted(imports_set - allowed_roots)
            warnings.append(f"Imports beyond allowed_dependencies: {extra}")

    return CodeAnalysisResult(
        syntax_valid=True,
        entry_point_present=entry_point_present,
        defined_functions=defined_functions,
        entry_point_parameters=entry_params,
        warnings=warnings,
        imports=sorted(imports_set),
        sloc=sloc,
    )
