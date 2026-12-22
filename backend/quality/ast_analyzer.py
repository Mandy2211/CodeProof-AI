"""Structural metrics from the Python AST (the code is parsed, never executed)."""

import ast

from backend.schemas.quality import ASTMetrics


_CONTROL_NODES = tuple(
    node
    for node in (
        ast.If,
        ast.For,
        ast.AsyncFor,
        ast.While,
        ast.Try,
        getattr(ast, "TryStar", None),
        ast.With,
        ast.AsyncWith,
        getattr(ast, "Match", None),
    )
    if node is not None
)
_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
_LOOPS = (ast.For, ast.AsyncFor, ast.While)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class ASTAnalyzer:
    """Computes problem-independent structural counts for arbitrary Python source."""

    CONTROL_NODES = _CONTROL_NODES

    @staticmethod
    def tree_depth(tree: ast.AST) -> int:
        """Maximum depth, computed iteratively (deep code cannot hit the recursion limit)."""
        deepest = 0
        stack = [(tree, 1)]
        while stack:
            node, depth = stack.pop()
            deepest = max(deepest, depth)
            stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
        return deepest

    def control_nesting(self, tree: ast.AST) -> int:
        """Deepest nesting of control structures; resets inside each function/class."""
        deepest = 0
        stack = [(tree, 0)]
        while stack:
            node, depth = stack.pop()
            for child in ast.iter_child_nodes(node):
                if isinstance(child, _SCOPE_NODES):
                    child_depth = 0
                elif isinstance(child, self.CONTROL_NODES):
                    # `elif` is represented as a nested If in orelse; do not count it twice.
                    is_elif = (
                        isinstance(child, ast.If)
                        and isinstance(node, ast.If)
                        and node.orelse == [child]
                    )
                    child_depth = depth if is_elif else depth + 1
                    deepest = max(deepest, child_depth)
                else:
                    child_depth = depth
                stack.append((child, child_depth))
        return deepest

    def analyze(self, source_code: str) -> ASTMetrics:
        tree = ast.parse(source_code)
        nodes = list(ast.walk(tree))

        def count(types) -> int:
            return sum(isinstance(node, types) for node in nodes)

        match_case = getattr(ast, "match_case", None)
        branch_types = (ast.If, ast.IfExp) + ((match_case,) if match_case else ())

        return ASTMetrics(
            total_nodes=len(nodes),
            function_count=count((ast.FunctionDef, ast.AsyncFunctionDef)),
            class_count=count(ast.ClassDef),
            loop_count=count(_LOOPS),
            branch_count=count(branch_types),
            comprehension_count=count(_COMPREHENSIONS),
            exception_handler_count=count(ast.ExceptHandler),
            lambda_count=count(ast.Lambda),
            return_count=count(ast.Return),
            import_count=count((ast.Import, ast.ImportFrom)),
            maximum_ast_depth=self.tree_depth(tree),
            maximum_control_nesting=self.control_nesting(tree),
        )
