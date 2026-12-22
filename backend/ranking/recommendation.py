"""Stage 6: deterministic, explainable recommendation (no LLM involved)."""

from backend.schemas.ranking import CandidateMetrics, RankingReport, Recommendation

_LABELS = {"median_runtime_ms": "runtime", "peak_memory_kb": "peak memory", "sloc": "SLOC",
           "cyclomatic_complexity": "max cyclomatic complexity"}


def _pct(old: float | None, new: float | None) -> float | None:
    if old in (None, 0) or new is None:
        return None
    return round((old - new) / old * 100, 1)


def _fmt(metric: str, value) -> str:
    if value is None:
        return "n/a"
    if metric == "median_runtime_ms":
        return f"{value:.3f} ms"
    if metric == "peak_memory_kb":
        return f"{value:.1f} KB"
    return str(value)


class RecommendationGenerator:
    def generate(self, ranking: RankingReport, speedups: dict[str, float | None] | None = None) -> Recommendation:
        excluded = {cid: d.reasons for cid, d in ranking.decisions.items() if d.status != "eligible"}
        caveats = [
            "Recommendation is relative to the evaluated candidates and the active verification policy.",
            "Security status means 'passed scoped checks', not a guarantee of security.",
        ]
        if ranking.recommended_candidate_id is None:
            held = [cid for cid, d in ranking.decisions.items() if d.status in ("review_required", "insufficient_evidence")]
            headline = "No implementation satisfies the current verification policy"
            reasons = []
            if held:
                reasons.append("Held for review or more evidence: " + ", ".join(held))
            rejected = [cid for cid, d in ranking.decisions.items() if d.status == "rejected"]
            if rejected:
                reasons.append("Rejected: " + ", ".join(rejected))
            return Recommendation(headline=headline, reasons=reasons, excluded=excluded, caveats=caveats)

        winner: CandidateMetrics = ranking.candidates[ranking.recommended_candidate_id]
        ranked = {r.candidate_id: r for r in ranking.ranked}
        top = ranked[winner.candidate_id]
        reasons = [
            f"Passed all eligibility gates: {winner.passed_verified_tests}/{winner.verified_tests} independently "
            f"verified tests, 0 confirmed functional failures, security {winner.security_status.replace('_', ' ')}.",
            ("Pareto-optimal: no eligible candidate is at least as good on every objective and better on one."
             if top.pareto_optimal else "Highest score among eligible candidates."),
            f"Preference score {top.score:.1f}/100 with weights "
            + ", ".join(f"{_LABELS[m]} {w:.0%}" for m, w in ranking.effective_weights.items()) + ".",
        ]
        if winner.correctness_source.startswith("inherited"):
            reasons.append(f"Correctness evidence inherited from {winner.parent_candidate_id} via Module 8 "
                           "equivalence on the regression suite (including holdout tests).")
        improvements: dict[str, float | None] = {}
        parent = ranking.candidates.get(winner.parent_candidate_id or "")
        if winner.candidate_type == "rewrite" and parent is not None:
            improvements = {
                "sloc_reduction_pct": _pct(parent.sloc, winner.sloc),
                "complexity_reduction_pct": _pct(parent.cyclomatic_complexity, winner.cyclomatic_complexity),
                "memory_reduction_pct": _pct(parent.peak_memory_kb, winner.peak_memory_kb),
                "runtime_speedup": (speedups or {}).get(winner.candidate_id),
            }
            parts = [f"{label} {value:+.1f}%" for label, value in
                     (("SLOC reduction", improvements["sloc_reduction_pct"]),
                      ("memory reduction", improvements["memory_reduction_pct"])) if value is not None]
            if improvements["runtime_speedup"]:
                parts.append(f"runtime speedup {improvements['runtime_speedup']:.2f}x")
            if parts:
                reasons.append(f"Versus its original {parent.candidate_id}: " + ", ".join(parts) + ".")

        trade_offs = []
        for other_id in ranking.frontier:
            if other_id == winner.candidate_id:
                continue
            other = ranking.candidates[other_id]
            better = [f"{_LABELS[m]} ({_fmt(m, getattr(other, m))} vs {_fmt(m, getattr(winner, m))})"
                      for m in ranking.objectives if getattr(other, m) < getattr(winner, m)]
            if better:
                trade_offs.append(f"{other_id} is also Pareto-optimal and better on " + ", ".join(better))
        for cid, reasons_list in excluded.items():
            metrics = ranking.candidates[cid]
            if winner.candidate_id != cid and metrics.sloc is not None and winner.sloc is not None and metrics.sloc < winner.sloc:
                trade_offs.append(f"{cid} is shorter ({metrics.sloc} SLOC) but was excluded: {reasons_list[0]}")

        kind = "rewrite of " + winner.parent_candidate_id if winner.candidate_type == "rewrite" else "original candidate"
        return Recommendation(
            candidate_id=winner.candidate_id, model_name=winner.model_name, candidate_type=winner.candidate_type,
            parent_candidate_id=winner.parent_candidate_id,
            headline=f"Recommend {winner.candidate_id} ({kind}, {winner.model_name})",
            reasons=reasons, trade_offs=trade_offs, improvements=improvements, excluded=excluded, caveats=caveats,
        )
