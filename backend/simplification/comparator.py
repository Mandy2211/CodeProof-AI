"""Structural before/after comparison and the (conservative) improvement policy."""

from backend.schemas.quality import QualityReport
from backend.schemas.simplification import StructuralDelta


def percentage_reduction(original: float, rewritten: float) -> float:
    if original <= 0:
        return 0.0
    return round((original - rewritten) / original * 100, 1)


def structural_delta(original: QualityReport, rewritten: QualityReport) -> StructuralDelta | None:
    """Separate SLOC / AST / complexity reductions plus an improvement decision.

    Policy (MVP, conservative): at least one metric must improve, and neither SLOC nor
    maximum cyclomatic complexity may get worse. This can reject refactorings that add
    lines while improving readability.
    """
    old, new = original.complexity, rewritten.complexity
    old_ast, new_ast = original.ast_metrics, rewritten.ast_metrics
    if None in (old, new, old_ast, new_ast):
        return None

    improved_any = (
        new.sloc < old.sloc
        or new_ast.total_nodes < old_ast.total_nodes
        or new.maximum_cyclomatic_complexity < old.maximum_cyclomatic_complexity
    )
    regressions = []
    if new.sloc > old.sloc:
        regressions.append(f"SLOC increased {old.sloc} -> {new.sloc}")
    if new.maximum_cyclomatic_complexity > old.maximum_cyclomatic_complexity:
        regressions.append(
            f"complexity increased {old.maximum_cyclomatic_complexity} -> "
            f"{new.maximum_cyclomatic_complexity}"
        )

    if regressions:
        reason = "; ".join(regressions)
    elif not improved_any:
        reason = "No structural metric improved"
    else:
        reason = ""

    return StructuralDelta(
        original_sloc=old.sloc,
        rewritten_sloc=new.sloc,
        original_ast_nodes=old_ast.total_nodes,
        rewritten_ast_nodes=new_ast.total_nodes,
        original_max_complexity=old.maximum_cyclomatic_complexity,
        rewritten_max_complexity=new.maximum_cyclomatic_complexity,
        sloc_reduction_pct=percentage_reduction(old.sloc, new.sloc),
        ast_node_reduction_pct=percentage_reduction(old_ast.total_nodes, new_ast.total_nodes),
        complexity_reduction_pct=percentage_reduction(
            old.maximum_cyclomatic_complexity, new.maximum_cyclomatic_complexity
        ),
        improved=improved_any and not regressions,
        reason=reason,
    )
