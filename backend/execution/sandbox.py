"""Host-side controller that runs one request per hardened, disposable Docker container."""

import json
import subprocess
import tempfile
import time
import uuid

from pydantic import ValidationError

from backend.schemas.execution import (
    ExecutionConfig,
    ExecutionRequest,
    ExecutionResult,
)


DEFAULT_IMAGE = "codeproof-sandbox:1.0"
MAX_REQUEST_BYTES = 1_000_000
MAX_RAW_OUTPUT_BYTES = 512_000
MAX_RAW_ERROR_BYTES = 4096

# Exit code 137 = SIGKILL, which inside a memory-limited container is almost always
# the kernel OOM killer.
_OOM_EXIT_CODE = 137


class SandboxUnavailableError(RuntimeError):
    """Raised when Docker or the sandbox image is not available."""


class DockerSandbox:
    """Executes ExecutionRequests inside a network-less, read-only, resource-limited container.

    Knows nothing about specifications, LLMs, or test suites.
    """

    def __init__(
        self,
        image: str = DEFAULT_IMAGE,
        config: ExecutionConfig | None = None,
        docker_binary: str = "docker",
    ):
        self.image = image
        self.config = config or ExecutionConfig()
        self.docker_binary = docker_binary

    # ------------------------------------------------------------------ helpers

    def check_available(self) -> None:
        """Raise SandboxUnavailableError unless the daemon is up and the image is built."""
        try:
            info = subprocess.run(
                [self.docker_binary, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SandboxUnavailableError(f"Docker CLI unavailable: {error}") from error

        if info.returncode != 0:
            raise SandboxUnavailableError(
                "Docker daemon is not running. Start Docker Desktop and retry."
            )

        image = subprocess.run(
            [self.docker_binary, "image", "inspect", self.image],
            capture_output=True,
            timeout=20,
        )
        if image.returncode != 0:
            # Docker Desktop occasionally fails `image inspect <tag>` for an image that
            # `docker run` resolves fine; the list lookup uses a different code path.
            listed = subprocess.run(
                [self.docker_binary, "images", "-q", self.image],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if listed.returncode == 0 and listed.stdout.strip():
                return
            raise SandboxUnavailableError(
                f"Sandbox image '{self.image}' not found. Build it with:\n"
                f"  docker build -t {self.image} ./sandbox"
            )

    def build_command(self, name: str) -> list[str]:
        config = self.config
        return [
            self.docker_binary, "run",
            "--rm",
            "--pull", "never",
            "--name", name,
            "-i",
            "--network", "none",
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--user", "10001:10001",
            "--memory", f"{config.memory_limit_mb}m",
            "--memory-swap", f"{config.memory_limit_mb}m",
            "--cpus", str(config.cpu_limit),
            "--pids-limit", str(config.process_limit),
            "--ulimit", "nofile=64:64",
            "--ulimit", "core=0:0",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--log-driver", "none",
            self.image,
        ]

    def build_payload(self, request: ExecutionRequest) -> bytes:
        data = request.model_dump()
        data["timeout_seconds"] = self.config.timeout_seconds
        return json.dumps(data, allow_nan=False).encode("utf-8")

    def cleanup(self, name: str) -> None:
        try:
            subprocess.run(
                [self.docker_binary, "rm", "-f", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
        except (subprocess.TimeoutExpired, OSError):
            pass

    @staticmethod
    def parse_output(
        raw_output: bytes,
        raw_error: bytes,
        returncode: int,
        wall_time_ms: float,
    ) -> ExecutionResult:
        """Convert container stdout/stderr/exit code into an ExecutionResult."""
        error_text = raw_error.decode("utf-8", errors="replace").strip()

        if len(raw_output) > MAX_RAW_OUTPUT_BYTES:
            return ExecutionResult(
                status="sandbox_error",
                error_type="OutputTooLarge",
                error_message="Container output exceeded size limit",
                wall_time_ms=wall_time_ms,
            )

        if returncode == _OOM_EXIT_CODE:
            return ExecutionResult(
                status="resource_limit",
                error_type="ContainerKilled",
                error_message="Container was killed (likely memory limit exceeded)",
                wall_time_ms=wall_time_ms,
            )

        if returncode != 0:
            return ExecutionResult(
                status="sandbox_error",
                error_type="ContainerExit",
                error_message=f"Exit code {returncode}: {error_text}"[:1000],
                wall_time_ms=wall_time_ms,
            )

        # The worker prints exactly one JSON line last; anything written directly to the
        # real stdout by generated code ends up before it.
        lines = [
            line
            for line in raw_output.decode("utf-8", errors="replace").splitlines()
            if line.strip()
        ]
        if not lines:
            return ExecutionResult(
                status="sandbox_error",
                error_type="EmptyOutput",
                error_message=(
                    "Worker produced no result (process exited early)"
                    + (f": {error_text}" if error_text else "")
                )[:1000],
                wall_time_ms=wall_time_ms,
            )

        try:
            data = json.loads(lines[-1])
            if not isinstance(data, dict):
                raise ValueError("Worker result is not a JSON object")
            data["wall_time_ms"] = wall_time_ms
            return ExecutionResult.model_validate(data)
        except (ValueError, ValidationError) as error:
            return ExecutionResult(
                status="sandbox_error",
                error_type="InvalidWorkerOutput",
                error_message=str(error)[:1000],
                wall_time_ms=wall_time_ms,
            )

    # -------------------------------------------------------------- execution

    def execute(self, request: ExecutionRequest) -> ExecutionResult:
        name = f"codeproof-{uuid.uuid4().hex}"
        config = self.config

        try:
            payload = self.build_payload(request)
        except (TypeError, ValueError) as error:
            return ExecutionResult(
                status="sandbox_error",
                error_type="InvalidRequest",
                error_message=f"Inputs are not JSON-serializable: {error}"[:1000],
            )

        if len(payload) > MAX_REQUEST_BYTES:
            return ExecutionResult(
                status="sandbox_error",
                error_type="RequestTooLarge",
                error_message="Request too large",
            )

        hard_timeout = config.timeout_seconds + config.startup_grace_seconds
        start = time.perf_counter()
        needs_cleanup = False

        try:
            # Temporary files stop unbounded container output accumulating in RAM.
            with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
                process = subprocess.Popen(
                    self.build_command(name),
                    stdin=subprocess.PIPE,
                    stdout=stdout,
                    stderr=stderr,
                )
                try:
                    process.communicate(input=payload, timeout=hard_timeout)
                except subprocess.TimeoutExpired:
                    needs_cleanup = True
                    self.cleanup(name)
                    process.kill()
                    process.communicate()
                    return ExecutionResult(
                        status="timeout",
                        error_type="TimeoutExpired",
                        error_message=(
                            f"Container exceeded hard time limit of {hard_timeout:g}s"
                        ),
                        wall_time_ms=(time.perf_counter() - start) * 1000,
                    )

                wall_time_ms = (time.perf_counter() - start) * 1000
                stdout.seek(0)
                stderr.seek(0)
                return self.parse_output(
                    stdout.read(MAX_RAW_OUTPUT_BYTES + 1),
                    stderr.read(MAX_RAW_ERROR_BYTES),
                    process.returncode,
                    wall_time_ms,
                )

        except (OSError, ValueError) as error:
            needs_cleanup = True
            return ExecutionResult(
                status="sandbox_error",
                error_type=type(error).__name__,
                error_message=str(error)[:1000],
            )

        finally:
            # --rm removes containers that exit normally; only force-remove otherwise.
            if needs_cleanup:
                self.cleanup(name)
