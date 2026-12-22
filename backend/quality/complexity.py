"""Size, cyclomatic complexity, Halstead and maintainability metrics via Radon."""

from radon.complexity import cc_rank, cc_visit
from radon.metrics import h_visit, mi_visit
from radon.raw import analyze
from radon.visitors import Class

from backend.schemas.quality import ComplexityMetrics


class ComplexityAnalyzer:
    """Wraps Radon. SLOC excludes comments, docstrings and blank lines."""

    def analyze(self, source_code: str) -> ComplexityMetrics:
        raw = analyze(source_code)

        # Radon reports classes as aggregate blocks as well as their methods;
        # only count functions and methods so nothing is counted twice.
        functions = [block for block in cc_visit(source_code) if not isinstance(block, Class)]
        complexities = {
            (f"{block.classname}.{block.name}" if getattr(block, "classname", None) else block.name):
            block.complexity
            for block in functions
        }
        values = list(complexities.values())
        average = sum(values) / len(values) if values else 0.0
        maximum = max(values, default=0)

        halstead = h_visit(source_code).total

        return ComplexityMetrics(
            loc=raw.loc,
            sloc=raw.sloc,
            logical_loc=raw.lloc,
            comment_lines=raw.comments,
            docstring_lines=raw.multi,
            blank_lines=raw.blank,
            average_cyclomatic_complexity=round(average, 3),
            maximum_cyclomatic_complexity=maximum,
            complexity_rank=cc_rank(maximum) if values else "A",
            maintainability_index=round(float(mi_visit(source_code, multi=True)), 3),
            halstead_volume=round(float(halstead.volume), 3),
            halstead_difficulty=round(float(halstead.difficulty), 3),
            halstead_effort=round(float(halstead.effort), 3),
            function_complexities=complexities,
        )
