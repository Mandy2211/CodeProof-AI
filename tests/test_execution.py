"""Tests for Module 5: Isolated Code Execution Engine.

Unit tests run offline. Integration tests (marked `docker`) need Docker running and
the sandbox image built: docker build -t codeproof-sandbox:1.0 ./sandbox
"""

import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

from backend.execution.orchestrator import (
    REFERENCE_ID,
    ExecutionOrchestrator,
    candidates_from_batch,
    save_report,
)
from backend.execution.property_runner import PropertyRunner
from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import (
    DockerSandbox,
    SandboxUnavailableError,
)
from backend.schemas.execution import (
    ExecutionConfig,
    ExecutionReport,
    ExecutionRequest,
    ExecutionResult,
)
from backend.schemas.implementation import CandidateImplementation, ImplementationBatch
from backend.schemas.oracle import (
    OracleBundle,
    OracleProperty,
    OracleReview,
    ReferenceImplementation,
)
from backend.schemas.specification import ParameterSpec, SoftwareSpecification
from backend.schemas.test_suite import GeneratedTestCase, InputDomain, TestSuite


ROOT = Path(__file__).resolve().parent.parent
DOUBLE_PROPERTY = (
    "def check(candidate, inputs):\n"
    "    return candidate(**inputs) == 2 * inputs['x']\n"
)


def _load_worker():
    spec = importlib.util.spec_from_file_location(
        "codeproof_sandbox_worker", ROOT / "sandbox" / "worker.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


worker = _load_worker()


def _prop(property_id="P001", code=DOUBLE_PROPERTY):
    return OracleProperty(
        property_id=property_id,
        description="Output is twice the input",
        requirement="Double the input",
        category="functional",
        assertion_code=code,
    )


# ---------------------------------------------------------------- worker (offline)


def _work(code, inputs, mode="function", property_code=None, entry_point="solve"):
    return worker.execute(
        {
            "source_code": code,
            "entry_point": entry_point,
            "inputs": inputs,
            "mode": mode,
            "property_code": property_code,
            "timeout_seconds": 5,
        }
    )


def test_worker_success_and_runtime():
    result = _work("def solve(x): return x * 2", {"x": 10})
    assert result["status"] == "success"
    assert result["output"] == 20
    assert result["runtime_ms"] >= 0
    assert result["input_mutated"] is False


def test_worker_runtime_error():
    result = _work("def solve(x): return x / 0", {"x": 10})
    assert result["status"] == "runtime_error"
    assert result["error_type"] == "ZeroDivisionError"


def test_worker_syntax_error():
    result = _work("def solve(x", {"x": 10})
    assert result["status"] == "syntax_error"


def test_worker_missing_entry_point():
    result = _work("def other(x): return x", {"x": 10})
    assert result["status"] == "runtime_error"
    assert "not defined" in result["error_message"]


def test_worker_input_mutation():
    result = _work("def solve(x):\n    x.sort()\n    return x", {"x": [3, 1, 2]})
    assert result["status"] == "success"
    assert result["output"] == [1, 2, 3]
    assert result["input_mutated"] is True


def test_worker_serialization_error():
    result = _work("def solve(x): return {1, 2}", {"x": 1})
    assert result["status"] == "serialization_error"
    nan = _work("def solve(x): return float('nan')", {"x": 1})
    assert nan["status"] == "serialization_error"


def test_worker_captures_stdout_with_limit():
    result = _work("def solve(x):\n    print('a' * 10000)\n    return x", {"x": 1})
    assert result["status"] == "success"
    assert len(result["stdout"]) == worker.MAX_CAPTURED_STDOUT


def test_worker_system_exit_is_runtime_error():
    result = _work("import sys\ndef solve(x):\n    sys.exit(3)", {"x": 1})
    assert result["status"] == "runtime_error"
    assert result["error_type"] == "SystemExit"


def test_worker_property_modes():
    passed = _work("def solve(x): return x * 2", {"x": 4}, "property", DOUBLE_PROPERTY)
    assert passed["status"] == "success" and passed["output"] is True

    failed = _work("def solve(x): return x + 1", {"x": 4}, "property", DOUBLE_PROPERTY)
    assert failed["status"] == "success" and failed["output"] is False

    non_bool = _work(
        "def solve(x): return x",
        {"x": 4},
        "property",
        "def check(candidate, inputs):\n    return 1",
    )
    assert non_bool["status"] == "runtime_error"
    assert non_bool["error_type"] == "TypeError"

    missing = _work(
        "def solve(x): return x", {"x": 4}, "property", "def nope(c, i): return True"
    )
    assert missing["status"] == "runtime_error"


@pytest.mark.skipif(
    not hasattr(__import__("signal"), "setitimer"), reason="SIGALRM unavailable"
)
def test_worker_internal_timeout():
    result = worker.execute(
        {
            "source_code": "def solve(x):\n    while True: pass",
            "entry_point": "solve",
            "inputs": {"x": 1},
            "timeout_seconds": 0.2,
        }
    )
    assert result["status"] == "timeout"


# ------------------------------------------------------- sandbox parsing (offline)


def test_build_command_contains_isolation_flags():
    sandbox = DockerSandbox(config=ExecutionConfig(memory_limit_mb=128, cpu_limit=0.5))
    command = sandbox.build_command("codeproof-test")
    joined = " ".join(command)
    for flag in (
        "--network none",
        "--read-only",
        "--cap-drop ALL",
        "no-new-privileges:true",
        "--memory 128m",
        "--memory-swap 128m",
        "--cpus 0.5",
        "--pids-limit 32",
        "--pull never",
    ):
        assert flag in joined
    assert command[-1] == sandbox.image
    assert "-v" not in command and "--volume" not in command


def test_payload_carries_timeout():
    sandbox = DockerSandbox(config=ExecutionConfig(timeout_seconds=2.5))
    payload = json.loads(
        sandbox.build_payload(
            ExecutionRequest(source_code="x", entry_point="f", inputs={"a": 1})
        )
    )
    assert payload["timeout_seconds"] == 2.5
    assert payload["inputs"] == {"a": 1}


def test_parse_output_uses_last_json_line():
    raw = b'garbage printed by candidate\n{"status": "success", "output": 5}\n'
    result = DockerSandbox.parse_output(raw, b"", 0, 12.0)
    assert result.status == "success"
    assert result.output == 5
    assert result.wall_time_ms == 12.0


def test_parse_output_failures():
    assert DockerSandbox.parse_output(b"", b"", 0, 1).status == "sandbox_error"
    assert DockerSandbox.parse_output(b"not json", b"", 0, 1).status == "sandbox_error"
    assert DockerSandbox.parse_output(b"", b"boom", 1, 1).status == "sandbox_error"
    assert DockerSandbox.parse_output(b"", b"", 137, 1).status == "resource_limit"
    bad_status = DockerSandbox.parse_output(b'{"status": "weird"}', b"", 0, 1)
    assert bad_status.status == "sandbox_error"


def test_execute_rejects_unserializable_inputs():
    result = DockerSandbox().execute(
        ExecutionRequest(source_code="", entry_point="f", inputs={"x": float("nan")})
    )
    assert result.status == "sandbox_error"
    assert result.error_type == "InvalidRequest"


# -------------------------------------------------------- orchestrator (offline)


class FakeSandbox:
    """Runs the real worker logic in-process for trusted test snippets only."""

    image = "fake-sandbox"

    def __init__(self):
        self.config = ExecutionConfig()
        self.calls = 0

    def execute(self, request):
        self.calls += 1
        data = request.model_dump()
        data["timeout_seconds"] = None
        return ExecutionResult.model_validate(worker.execute(data))


def _spec():
    return SoftwareSpecification(
        title="Double",
        original_requirement="Double a number",
        description="Return twice the input",
        task_type="utility",
        entry_point="solve",
        parameters=[ParameterSpec(name="x", data_type="int", description="number")],
        return_type="int",
        return_description="twice x",
        functional_requirements=["Return 2 * x"],
        execution_type="pure_function",
    )


def _hash(spec):
    return hashlib.sha256(spec.model_dump_json().encode("utf-8")).hexdigest()


def _oracle(spec, status="reviewed"):
    return OracleBundle(
        specification_hash=_hash(spec),
        reference_model="m",
        property_model="m",
        reviewer_model="m",
        reference=ReferenceImplementation(
            source_code="def solve(x):\n    return x * 2\n", explanation="ref"
        ),
        properties=[_prop("P001"), _prop("P002")],
        review=OracleReview(verdict="acceptable"),
        status=status,
    )


def _suite(spec, n=3):
    return TestSuite(
        specification_hash=_hash(spec),
        generation_model="m",
        seed=42,
        input_domains={"x": InputDomain(data_type="integer")},
        test_cases=[
            GeneratedTestCase(
                test_id=f"TC_{i:04d}",
                inputs={"x": i},
                category="normal",
                description="t",
                target_properties=["P001", "P999"],
                input_validity="valid",
            )
            for i in range(1, n + 1)
        ],
        potential_failure_modes=[],
    )


def test_orchestrator_records_reference_candidates_and_properties(tmp_path):
    spec = _spec()
    sandbox = FakeSandbox()
    report = ExecutionOrchestrator(sandbox).execute_suite(
        specification=spec,
        candidates={
            "good": "def solve(x): return x + x",
            "bad": "def solve(x): return x + 1",
        },
        oracle=_oracle(spec),
        test_suite=_suite(spec),
        max_tests=2,
        max_property_checks=3,
    )

    assert isinstance(report, ExecutionReport)
    assert report.candidate_ids == ["good", "bad"]
    assert len(report.records) == 2
    first = report.records[0]
    assert first.reference.output == 2
    assert first.candidates["good"].output == 2
    assert first.candidates["bad"].output == 2  # 1 + 1 coincides with 2 * 1
    second = report.records[1]
    assert second.candidates["bad"].output == 3

    # Budget of 3 covers exactly one property across the 3 implementations; the
    # unknown target property P999 is ignored.
    assert set(first.properties) == {REFERENCE_ID, "good", "bad"}
    assert [r.status for r in first.properties["good"]] == ["passed"]
    assert second.properties == {}
    assert report.property_checks_skipped == 3

    path = save_report(report, tmp_path)
    assert ExecutionReport.model_validate_json(path.read_text(encoding="utf-8"))


def test_orchestrator_validations():
    spec = _spec()
    orchestrator = ExecutionOrchestrator(FakeSandbox())
    other = _spec().model_copy(update={"title": "Other"})

    with pytest.raises(ValueError, match="Oracle specification"):
        orchestrator.execute_suite(other, {"a": "x"}, _oracle(spec), _suite(spec))
    with pytest.raises(ValueError, match="review"):
        orchestrator.execute_suite(spec, {"a": "x"}, _oracle(spec, "uncertain"), _suite(spec))
    with pytest.raises(ValueError, match="No candidate"):
        orchestrator.execute_suite(spec, {}, _oracle(spec), _suite(spec))
    with pytest.raises(ValueError, match="reserved"):
        orchestrator.execute_suite(spec, {REFERENCE_ID: "x"}, _oracle(spec), _suite(spec))


def test_candidates_from_batch_filters_and_checks_hash():
    spec = _spec()
    batch = ImplementationBatch(
        spec_title=spec.title,
        entry_point=spec.entry_point,
        specification=spec,
        candidates=[
            CandidateImplementation(
                candidate_id="C001", provider="p", model="m", status="generated",
                code="def solve(x): return 2 * x", syntax_valid=True,
                entry_point_present=True,
            ),
            CandidateImplementation(
                candidate_id="C002", provider="p", model="m", status="failed",
            ),
            CandidateImplementation(
                candidate_id="C003", provider="p", model="m", status="generated",
                code="def solve(x", syntax_valid=False,
            ),
        ],
        successful_count=2,
        failed_count=1,
    )
    assert candidates_from_batch(batch, spec) == {"C001": "def solve(x): return 2 * x"}

    other = spec.model_copy(update={"title": "Other"})
    with pytest.raises(ValueError, match="mismatch"):
        candidates_from_batch(batch, other)


# ---------------------------------------------------- Docker integration tests


@pytest.fixture(scope="module")
def sandbox():
    candidate = DockerSandbox(config=ExecutionConfig(timeout_seconds=3))
    try:
        candidate.check_available()
    except (SandboxUnavailableError, OSError, subprocess.TimeoutExpired) as error:
        pytest.skip(f"Docker sandbox unavailable: {error}")
    return candidate


docker = pytest.mark.docker


@docker
def test_normal_execution(sandbox):
    result = FunctionRunner(sandbox).run("def solve(x): return x * 2", "solve", {"x": 10})
    assert result.status == "success"
    assert result.output == 20
    assert result.runtime_ms is not None and result.wall_time_ms > result.runtime_ms


@docker
def test_runtime_error(sandbox):
    result = FunctionRunner(sandbox).run("def solve(x): return x / 0", "solve", {"x": 10})
    assert result.status == "runtime_error"
    assert result.error_type == "ZeroDivisionError"


@docker
def test_timeout(sandbox):
    result = FunctionRunner(sandbox).run(
        "def solve(x):\n    while True: pass", "solve", {"x": 10}
    )
    assert result.status == "timeout"


@docker
def test_syntax_error(sandbox):
    result = FunctionRunner(sandbox).run("def solve(x", "solve", {"x": 10})
    assert result.status == "syntax_error"


@docker
def test_input_mutation(sandbox):
    result = FunctionRunner(sandbox).run(
        "def solve(x):\n    x.sort()\n    return x", "solve", {"x": [3, 1, 2]}
    )
    assert result.status == "success"
    assert result.input_mutated is True


@docker
def test_no_input_mutation(sandbox):
    result = FunctionRunner(sandbox).run(
        "def solve(x): return sorted(x)", "solve", {"x": [3, 1, 2]}
    )
    assert result.status == "success"
    assert result.input_mutated is False


@docker
def test_read_only_filesystem(sandbox):
    code = (
        "def solve(x):\n"
        "    with open('/app/test.txt', 'w') as f:\n"
        "        f.write('test')\n"
        "    return x\n"
    )
    result = FunctionRunner(sandbox).run(code, "solve", {"x": 10})
    assert result.status == "runtime_error"


@docker
def test_network_disabled(sandbox):
    code = (
        "import socket\n"
        "def solve(x):\n"
        "    socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
        "    return x\n"
    )
    result = FunctionRunner(sandbox).run(code, "solve", {"x": 10})
    assert result.status == "runtime_error"


@docker
def test_memory_limit(sandbox):
    result = FunctionRunner(sandbox).run(
        "def solve(x): return len(bytearray(1024 * 1024 * 1024))", "solve", {"x": 1}
    )
    assert result.status == "resource_limit"


@docker
def test_property_execution(sandbox):
    result = PropertyRunner(sandbox).run(
        "def solve(x): return x * 2", "solve", {"x": 10}, _prop("P001")
    )
    assert result.status == "passed"


@docker
def test_property_failure(sandbox):
    result = PropertyRunner(sandbox).run(
        "def solve(x): return x + 1", "solve", {"x": 10}, _prop("P002")
    )
    assert result.status == "failed"
