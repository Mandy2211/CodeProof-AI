"""CodeProof sandbox worker.

Runs INSIDE the restricted Docker container only. Reads one JSON request from stdin,
executes a candidate function (or a behavioural property against it) and prints a
single JSON result line to stdout. Never import or run this on the host backend.
"""

import contextlib
import copy
import gc
import hashlib
import io
import json
import signal
import statistics
import sys
import time
import tracemalloc


MAX_REQUEST_BYTES = 1_000_000
MAX_OUTPUT_BYTES = 256_000
MAX_CAPTURED_STDOUT = 4096
MAX_ERROR_CHARS = 1000
MAX_POST_INPUT_BYTES = 64_000
MAX_PROFILE_OUTPUT_BYTES = 16_000
MAX_REPETITIONS = 50

# Keep a handle on the real stdout before any generated code runs.
_RESULT_STREAM = sys.stdout


class ExecutionTimeout(BaseException):
    """Raised by the interval timer when the function exceeds its time limit."""


class LimitedOutput(io.TextIOBase):
    """Text sink that keeps only the first ``limit`` characters written to it."""

    def __init__(self, limit=MAX_CAPTURED_STDOUT):
        self.limit = limit
        self.parts = []
        self.size = 0

    def writable(self):
        return True

    def write(self, text):
        remaining = self.limit - self.size
        if remaining > 0:
            chunk = str(text)[:remaining]
            self.parts.append(chunk)
            self.size += len(chunk)
        return len(text)

    def getvalue(self):
        return "".join(self.parts)


def _on_timeout(signum, frame):
    raise ExecutionTimeout()


@contextlib.contextmanager
def time_limit(seconds):
    """Interrupt pure-Python code after ``seconds``.

    Uses SIGALRM where available (Linux containers). Long-running C calls are not
    interruptible this way; the host-side hard timeout covers those.
    """
    if not seconds or not hasattr(signal, "setitimer"):
        yield
        return

    previous = signal.signal(signal.SIGALRM, _on_timeout)
    signal.setitimer(signal.ITIMER_REAL, float(seconds))
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _set_error(result, status, error_type, message):
    result["status"] = status
    result["error_type"] = error_type
    result["error_message"] = str(message)[:MAX_ERROR_CHARS]


def _load_callable(source, filename, name, label):
    namespace = {"__name__": filename.strip("<>")}
    compiled = compile(source, filename, "exec")
    exec(compiled, namespace)
    function = namespace.get(name)
    if not callable(function):
        raise ValueError(f"{label} '{name}' is not defined or not callable")
    return function


def execute(request):
    """Execute one request and return a JSON-serializable result dict."""
    captured = LimitedOutput()
    result = {
        "status": "success",
        "output": None,
        "runtime_ms": None,
        "error_type": None,
        "error_message": None,
        "stdout": "",
        "input_mutated": None,
        "post_execution_inputs": None,
    }

    timeout = request.get("timeout_seconds")
    mode = request.get("mode", "function")
    start = None

    try:
        if not isinstance(request.get("inputs"), dict):
            raise TypeError("inputs must be a JSON object")

        inputs = copy.deepcopy(request["inputs"])
        original_inputs = copy.deepcopy(inputs)

        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            # Module-level code also runs under the time limit.
            with time_limit(timeout):
                function = _load_callable(
                    request["source_code"],
                    "<candidate>",
                    request["entry_point"],
                    "Entry point",
                )

                if mode == "property":
                    if not request.get("property_code"):
                        raise ValueError("Property mode requires property_code")
                    check = _load_callable(
                        request["property_code"],
                        "<property>",
                        "check",
                        "Property function",
                    )
                    start = time.perf_counter_ns()
                    output = check(function, inputs)
                    end = time.perf_counter_ns()
                    if type(output) is not bool:
                        raise TypeError(
                            f"Property must return bool, got {type(output).__name__}"
                        )
                else:
                    start = time.perf_counter_ns()
                    output = function(**inputs)
                    end = time.perf_counter_ns()

        result["runtime_ms"] = (end - start) / 1_000_000
        result["input_mutated"] = inputs != original_inputs
        if result["input_mutated"]:
            # Record the final input state so two mutating implementations can be compared.
            try:
                encoded_inputs = json.dumps(inputs, allow_nan=False)
                if len(encoded_inputs.encode("utf-8")) <= MAX_POST_INPUT_BYTES:
                    result["post_execution_inputs"] = inputs
            except (TypeError, ValueError, RecursionError):
                pass

        try:
            encoded = json.dumps(output, allow_nan=False)
            if len(encoded.encode("utf-8")) > MAX_OUTPUT_BYTES:
                raise ValueError("Output exceeds size limit")
            result["output"] = output
        except (TypeError, ValueError, RecursionError) as error:
            _set_error(result, "serialization_error", type(error).__name__, error)

    except ExecutionTimeout:
        _set_error(
            result,
            "timeout",
            "ExecutionTimeout",
            f"Execution exceeded {timeout} seconds",
        )
        if start is not None:
            result["runtime_ms"] = (time.perf_counter_ns() - start) / 1_000_000

    except SyntaxError as error:
        # Only compile-time syntax errors in the submitted code count as syntax_error.
        if start is None:
            _set_error(result, "syntax_error", type(error).__name__, error)
        else:
            _set_error(result, "runtime_error", type(error).__name__, error)

    except MemoryError:
        _set_error(result, "resource_limit", "MemoryError", "Memory allocation failed")

    except BaseException as error:  # noqa: BLE001 - generated code may raise anything
        _set_error(result, "runtime_error", type(error).__name__, error)

    result["stdout"] = captured.getvalue()
    return result


def _percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (position - lower) * (ordered[upper] - ordered[lower])


def profile(request):
    """Time repeated calls INSIDE the container (no Docker start-up in the numbers).

    Inputs are deep-copied outside the timed region before every call. Runtime and
    memory are measured in separate runs because tracemalloc slows allocation.
    """
    captured = LimitedOutput()
    result = {
        "status": "success",
        "output": None,
        "output_digest": None,
        "runtime_ms": None,
        "runtime_samples_ms": [],
        "peak_memory_kb": None,
        "error_type": None,
        "error_message": None,
        "stdout": "",
        "input_mutated": None,
    }
    timeout = request.get("timeout_seconds")
    repetitions = max(1, min(int(request.get("repetitions") or 7), MAX_REPETITIONS))
    warmup = max(0, min(int(request.get("warmup") or 0), MAX_REPETITIONS))
    started = False

    try:
        if not isinstance(request.get("inputs"), dict):
            raise TypeError("inputs must be a JSON object")
        inputs = request["inputs"]

        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            with time_limit(timeout):
                function = _load_callable(
                    request["source_code"], "<candidate>", request["entry_point"], "Entry point"
                )
                started = True

                # First call doubles as the functional check for this workload.
                arguments = copy.deepcopy(inputs)
                output = function(**arguments)
                result["input_mutated"] = arguments != inputs
                for _ in range(max(0, warmup - 1)):
                    function(**copy.deepcopy(inputs))

                samples = []
                for _ in range(repetitions):
                    arguments = copy.deepcopy(inputs)
                    gc.collect()
                    gc.disable()
                    try:
                        begin = time.perf_counter_ns()
                        function(**arguments)
                        finish = time.perf_counter_ns()
                    finally:
                        gc.enable()
                    samples.append((finish - begin) / 1_000_000)
                    result["runtime_samples_ms"] = samples

                arguments = copy.deepcopy(inputs)
                gc.collect()
                tracemalloc.start()
                try:
                    function(**arguments)
                    result["peak_memory_kb"] = tracemalloc.get_traced_memory()[1] / 1024
                finally:
                    tracemalloc.stop()

        result["runtime_ms"] = statistics.median(samples)
        result["p95_runtime_ms"] = _percentile(samples, 0.95)

        try:
            encoded = json.dumps(output, allow_nan=False, sort_keys=True)
            result["output_digest"] = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
            if len(encoded.encode("utf-8")) <= MAX_PROFILE_OUTPUT_BYTES:
                result["output"] = output
        except (TypeError, ValueError, RecursionError) as error:
            _set_error(result, "serialization_error", type(error).__name__, error)

    except ExecutionTimeout:
        _set_error(result, "timeout", "ExecutionTimeout", f"Profiling exceeded {timeout} seconds")
    except SyntaxError as error:
        _set_error(result, "runtime_error" if started else "syntax_error", type(error).__name__, error)
    except MemoryError:
        _set_error(result, "resource_limit", "MemoryError", "Memory allocation failed")
    except BaseException as error:  # noqa: BLE001
        _set_error(result, "runtime_error", type(error).__name__, error)

    result["stdout"] = captured.getvalue()
    return result


def _emit(payload):
    _RESULT_STREAM.write(json.dumps(payload, allow_nan=False) + "\n")
    _RESULT_STREAM.flush()


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST_BYTES + 1)
        if len(raw) > MAX_REQUEST_BYTES:
            raise ValueError("Request exceeds size limit")
        request = json.loads(raw)
        _emit(profile(request) if request.get("mode") == "profile" else execute(request))
    except BaseException as error:  # noqa: BLE001
        _emit(
            {
                "status": "sandbox_error",
                "error_type": type(error).__name__,
                "error_message": str(error)[:MAX_ERROR_CHARS],
            }
        )


if __name__ == "__main__":
    main()
