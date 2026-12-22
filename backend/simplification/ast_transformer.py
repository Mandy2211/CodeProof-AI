"""Conservative, deterministic AST simplifications.

Only transformations whose behaviour is preserved under Python semantics are applied:

- ``if c: return True / else: return False``  ->  ``return bool(c)``
- ``if c: return False / else: return True``  ->  ``return not c``
  (also the no-``else`` form followed by the opposite ``return``)
- ``x = expr; return x``  ->  ``return expr`` inside functions, when ``x`` is not
  global/nonlocal, not used in ``expr`` and not captured by a nested scope.

Identical-branch removal is deliberately NOT done: evaluating the condition may have
side effects or raise. ``ast.unparse`` drops comments and normalizes formatting.
"""

import ast


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
                  ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def _bool_return(statements: list[ast.stmt]) -> bool | None:
    if len(statements) == 1 and isinstance(statements[0], ast.Return):
        value = statements[0].value
        if isinstance(value, ast.Constant) and type(value.value) is bool:
            return value.value
    return None


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _bool_is_shadowed(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "bool" and isinstance(node.ctx, (ast.Store, ast.Del)):
            return True
        if isinstance(node, (*_FUNCTIONS, ast.ClassDef)) and node.name == "bool":
            return True
        if isinstance(node, ast.arg) and node.arg == "bool":
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any((alias.asname or alias.name) == "bool" for alias in node.names):
                return True
    return False


class ASTSimplifier:
    """Applies the conservative rules above and reports what changed."""

    def simplify(self, source_code: str) -> tuple[str, list[str]]:
        tree = ast.parse(source_code)
        self.changes: list[str] = []
        self.use_bool = not _bool_is_shadowed(tree)

        self._process_lists(tree, protected=None)
        if not self.changes:
            return source_code, []
        ast.fix_missing_locations(tree)
        return ast.unparse(tree) + "\n", self.changes

    # ---------------------------------------------------------------- walking

    def _process_lists(self, node: ast.AST, protected: set[str] | None) -> None:
        """Rewrite statement lists. ``protected`` is None outside functions."""
        for child in ast.iter_child_nodes(node):
            if isinstance(child, _FUNCTIONS):
                self._process_lists(child, self._protected_names(child))
            else:
                self._process_lists(child, protected)

        for field in ("body", "orelse", "finalbody"):
            statements = getattr(node, field, None)
            if isinstance(statements, list) and statements and isinstance(statements[0], ast.stmt):
                setattr(node, field, self._simplify_statements(statements, protected))

    @staticmethod
    def _protected_names(function: ast.AST) -> set[str]:
        protected: set[str] = set()
        for node in ast.walk(function):
            if isinstance(node, (ast.Global, ast.Nonlocal)):
                protected.update(node.names)
        for child in ast.iter_child_nodes(function):
            for node in ast.walk(child):
                if isinstance(node, _NESTED_SCOPES) and node is not function:
                    protected.update(_names(node))
        return protected

    # ------------------------------------------------------------- transforms

    def _condition_return(self, test: ast.expr, value: bool, line: int) -> ast.Return:
        if value:
            if self.use_bool:
                expression = ast.Call(func=ast.Name("bool", ast.Load()), args=[test], keywords=[])
                self.changes.append(f"line {line}: boolean if/else -> return bool(condition)")
            else:
                expression = ast.UnaryOp(ast.Not(), ast.UnaryOp(ast.Not(), test))
                self.changes.append(f"line {line}: boolean if/else -> return not not condition")
        else:
            expression = ast.UnaryOp(ast.Not(), test)
            self.changes.append(f"line {line}: inverted boolean if/else -> return not condition")
        return ast.copy_location(ast.Return(value=expression), test)

    def _simplify_statements(
        self, statements: list[ast.stmt], protected: set[str] | None
    ) -> list[ast.stmt]:
        result: list[ast.stmt] = []
        index = 0
        while index < len(statements):
            current = statements[index]
            following = statements[index + 1] if index + 1 < len(statements) else None

            if isinstance(current, ast.If):
                first, second = _bool_return(current.body), _bool_return(current.orelse)
                if first is not None and second is not None and first != second:
                    result.append(self._condition_return(current.test, first, current.lineno))
                    index += 1
                    continue
                if (
                    first is not None
                    and not current.orelse
                    and isinstance(following, ast.Return)
                    and isinstance(following.value, ast.Constant)
                    and type(following.value.value) is bool
                    and following.value.value != first
                ):
                    result.append(self._condition_return(current.test, first, current.lineno))
                    index += 2
                    continue

            if (
                protected is not None
                and isinstance(current, ast.Assign)
                and len(current.targets) == 1
                and isinstance(current.targets[0], ast.Name)
                and isinstance(following, ast.Return)
                and isinstance(following.value, ast.Name)
            ):
                name = current.targets[0].id
                if (
                    following.value.id == name
                    and name not in protected
                    and name not in _names(current.value)
                ):
                    result.append(ast.copy_location(ast.Return(value=current.value), current))
                    self.changes.append(
                        f"line {current.lineno}: inlined variable '{name}' into return"
                    )
                    index += 2
                    continue

            result.append(current)
            index += 1
        return result
