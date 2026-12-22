"""Hashing and environment capture so an evaluation can be re-checked without new LLM calls."""

import hashlib
import json
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from typing import Any

from backend.schemas.evidence import EnvironmentInfo

TOOLS = ("bandit", "ruff", "radon", "numpy", "hypothesis", "pydantic", "litellm", "pip-audit")
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"gsk_[A-Za-z0-9]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)(\s*[=:]\s*)['\"]?[A-Za-z0-9_\-]{12,}"),
]


def hash_source(source_code: str) -> str:
    return hashlib.sha256(source_code.encode("utf-8")).hexdigest()


def hash_json(data: Any) -> str:
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False, default=str)
    return hash_source(canonical)


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def tool_versions() -> dict[str, str | None]:
    versions: dict[str, str | None] = {}
    for tool in TOOLS:
        try:
            versions[tool] = metadata.version(tool)
        except metadata.PackageNotFoundError:
            versions[tool] = None
    return versions


def sandbox_details(docker_binary: str, image: str) -> tuple[str | None, str | None]:
    """Image id and the Python version actually inside the sandbox (not the host's)."""
    image_id = python = None
    try:
        listed = subprocess.run([docker_binary, "images", "-q", "--no-trunc", image],
                                capture_output=True, text=True, timeout=20)
        image_id = listed.stdout.strip().splitlines()[0] if listed.stdout.strip() else None
        run = subprocess.run(
            [docker_binary, "run", "--rm", "--pull", "never", "--network", "none", "--entrypoint", "python",
             image, "-c", "import sys; print(sys.version.split()[0])"],
            capture_output=True, text=True, timeout=60,
        )
        python = run.stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired, IndexError):
        pass
    return image_id, python


def capture_environment(sandbox=None, models: dict[str, str | None] | None = None,
                        seeds: dict[str, int | None] | None = None, inspect_sandbox: bool = True) -> EnvironmentInfo:
    info = EnvironmentInfo(
        python_version=sys.version.split()[0], platform=platform.platform(),
        tool_versions=tool_versions(), models=models or {}, seeds=seeds or {},
    )
    if sandbox is not None:
        info.sandbox_image = getattr(sandbox, "image", None)
        config = getattr(sandbox, "config", None)
        if config is not None:
            info.execution_limits = config.model_dump()
        if inspect_sandbox and getattr(sandbox, "docker_binary", None):
            info.sandbox_image_id, info.sandbox_python = sandbox_details(sandbox.docker_binary, sandbox.image)
    return info


def redact(value: Any) -> Any:
    """Scrub credential-looking strings before a report leaves the machine (API / UI)."""
    if isinstance(value, str):
        for pattern in _SECRET_PATTERNS:
            value = pattern.sub("[REDACTED]", value)
        return value
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value
