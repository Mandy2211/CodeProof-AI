"""Security regression: original versus simplified implementation on identical checks."""

from collections import Counter

from backend.schemas.security import SecurityFinding, SecurityRegression, SecurityReport


def signature(finding: SecurityFinding) -> str:
    return f"{finding.source}:{finding.rule_id}:{finding.category}:{finding.severity}"


class SecurityRegressionChecker:
    """The dynamic comparison (newly failing validated test IDs) is the primary signal.
    Static signature counts are only a preliminary indicator: two different weaknesses
    can share a scanner rule."""

    def compare(self, original: SecurityReport, rewritten: SecurityReport) -> SecurityRegression:
        before = {o.test_id: o.outcome for o in original.dynamic_outcomes}
        after = {o.test_id: o.outcome for o in rewritten.dynamic_outcomes}
        regression = SecurityRegression(original_id=original.candidate_id, rewrite_id=rewritten.candidate_id)
        for test_id, outcome in after.items():
            old = before.get(test_id)
            if outcome == "failed" and old != "failed":
                regression.newly_failing_tests.append(test_id)
            elif outcome == "inconclusive" and old == "passed":
                regression.newly_inconclusive_tests.append(test_id)
            elif outcome == "passed" and old == "failed":
                regression.fixed_tests.append(test_id)

        old_static = Counter(signature(f) for f in original.findings
                             if f.source != "dynamic_security_test" and f.status != "dismissed")
        new_static = Counter(signature(f) for f in rewritten.findings
                             if f.source != "dynamic_security_test" and f.status != "dismissed")
        regression.new_static_signatures = sorted((new_static - old_static).elements())
        regression.resolved_static_signatures = sorted((old_static - new_static).elements())
        regression.regressed = bool(regression.newly_failing_tests) or any(
            sig.endswith((":high", ":critical")) for sig in regression.new_static_signatures
        )
        if regression.newly_inconclusive_tests:
            regression.note = "Some checks that passed on the original are inconclusive on the rewrite"
        return regression
