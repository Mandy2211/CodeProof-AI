"""Regression verification: does the rewrite behave exactly like the original?"""

from typing import Any

from backend.adversarial.comparator import OutputComparator
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox
from backend.schemas.execution import ExecutionResult, PropertyResult
from backend.schemas.oracle import OracleProperty
from backend.schemas.simplification import RegressionFailure, RegressionTest, VerificationResult
from backend.simplification.regression_suite import input_key


class RegressionVerifier:
    """Compares original and rewrite on identical inputs. Preserving a bug still counts
    as preservation: correctness evidence stays with Module 6."""

    def __init__(
        self,
        sandbox: DockerSandbox | None = None,
        comparator: OutputComparator | None = None,
        max_failures: int = 3,
    ):
        self.sandbox = sandbox or DockerSandbox()
        self.runner = FunctionRunner(self.sandbox)
        self.property_runner = PropertyRunner(self.sandbox)
        self.comparator = comparator or OutputComparator()
        self.max_failures = max_failures

    def equivalent(
        self, original: ExecutionResult, rewritten: ExecutionResult
    ) -> tuple[bool | None, str]:
        """(True, '') preserved, (False, reason) changed, (None, reason) inconclusive."""
        if "sandbox_error" in (original.status, rewritten.status):
            return None, "sandbox error"
        if original.status != rewritten.status:
            return False, f"status changed: {original.status} -> {rewritten.status}"
        if original.status in ("timeout", "resource_limit"):
            return None, f"both hit {original.status}"
        if original.status == "runtime_error":
            if original.error_type != rewritten.error_type:
                return False, (
                    f"exception changed: {original.error_type} -> {rewritten.error_type}"
                )
            return True, ""
        if original.status != "success":
            return True, ""

        if not self.comparator.equal(original.output, rewritten.output):
            return False, "output differs"
        if bool(original.input_mutated) != bool(rewritten.input_mutated):
            return False, (
                "input mutation behaviour changed: "
                f"{bool(original.input_mutated)} -> {bool(rewritten.input_mutated)}"
            )
        if original.input_mutated:
            if original.post_execution_inputs is None or rewritten.post_execution_inputs is None:
                return None, "final input state not recorded"
            if not self.comparator.equal(
                original.post_execution_inputs, rewritten.post_execution_inputs
            ):
                return False, "final input state differs"
        return True, ""

    @staticmethod
    def _observable(result: ExecutionResult) -> Any:
        if result.status == "success":
            return result.output
        if result.status == "runtime_error":
            return f"<{result.error_type}>"
        return f"<{result.status}>"

    def verify(
        self,
        original_code: str,
        rewritten_code: str,
        entry_point: str,
        tests: list[RegressionTest],
        known_original: dict[str, ExecutionResult] | None = None,
        known_reference: dict[str, ExecutionResult] | None = None,
        reference_code: str | None = None,
    ) -> VerificationResult:
        key = input_key
        known_original = known_original or {}
        known_reference = known_reference or {}
        result = VerificationResult()

        for test in tests:
            original = known_original.get(key(test.inputs))
            if original is None or (original.input_mutated and original.post_execution_inputs is None):
                original = self.runner.run(original_code, entry_point, test.inputs)
            rewritten = self.runner.run(rewritten_code, entry_point, test.inputs)

            result.tests_run += 1
            result.holdout_tests_run += test.holdout
            same, reason = self.equivalent(original, rewritten)
            if same is None:
                result.tests_inconclusive += 1
                continue
            if same:
                result.tests_preserved += 1
                result.holdout_tests_preserved += test.holdout
                continue

            reference = known_reference.get(key(test.inputs))
            if reference is None and reference_code:
                reference = self.runner.run(reference_code, entry_point, test.inputs)
            repair = False
            if reference is not None and reference.status != "sandbox_error":
                repair = (
                    self.equivalent(reference, rewritten)[0] is True
                    and self.equivalent(reference, original)[0] is False
                )
            result.failures.append(RegressionFailure(
                test_id=test.test_id,
                inputs=test.inputs,
                source=test.source,
                original_output=self._observable(original),
                rewritten_output=self._observable(rewritten),
                reference_output=self._observable(reference) if reference else None,
                reason=reason + (" (rewrite matches the reference: possible repair)" if repair else ""),
                possible_repair=repair,
            ))
            if len(result.failures) >= self.max_failures:
                break
        return result

    def property_baseline(
        self,
        original_code: str,
        entry_point: str,
        inputs_list: list[dict[str, Any]],
        properties: dict[str, OracleProperty],
        max_runs: int,
    ) -> list[tuple[dict[str, Any], PropertyResult]]:
        """Run each property on the original over successive inputs, round-robin."""
        history: list[tuple[dict[str, Any], PropertyResult]] = []
        for inputs in inputs_list:
            for prop in properties.values():
                if len(history) >= max_runs:
                    return history
                history.append(
                    (inputs, self.property_runner.run(original_code, entry_point, inputs, prop))
                )
        return history

    def verify_properties(
        self,
        rewritten_code: str,
        entry_point: str,
        history: list[tuple[dict[str, Any], PropertyResult]],
        properties: dict[str, OracleProperty],
        result: VerificationResult,
        max_checks: int = 10,
        original_code: str | None = None,
        baseline_inputs: list[dict[str, Any]] | None = None,
    ) -> VerificationResult:
        """Re-run properties the ORIGINAL passed; any failure now is a property regression.

        When no Module 5 property history exists for the original (e.g. it was
        supplied directly), a baseline is first established by running the
        properties on the original over the given inputs.
        """
        if not history and original_code and baseline_inputs:
            history = self.property_baseline(
                original_code, entry_point, baseline_inputs, properties, max_checks
            )
        for inputs, original in history:
            if result.property_checks_run >= max_checks:
                break
            prop = properties.get(original.property_id)
            if prop is None or original.status != "passed":
                continue
            outcome = self.property_runner.run(rewritten_code, entry_point, inputs, prop)
            result.property_checks_run += 1
            if outcome.status == "failed":
                result.property_regressions.append(f"{prop.property_id} on {inputs}")
            elif outcome.status == "error":
                if outcome.execution.status == "sandbox_error":
                    result.property_checks_inconclusive += 1
                else:
                    result.property_regressions.append(
                        f"{prop.property_id} errored ({outcome.execution.error_type}) on {inputs}"
                    )
        return result
