"""Shared helpers for running external scanners on untrusted source code."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_SECRET_MARKERS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def scrubbed_env() -> dict[str, str]:
    """Scanners never see application secrets (API keys etc.)."""
    return {k: v for k, v in os.environ.items() if not any(m in k.upper() for m in _SECRET_MARKERS)}


def run_tool(args: list[str], source_code: str, filename: str = "candidate.py",
             timeout: float = 60.0) -> tuple[subprocess.CompletedProcess | None, str]:
    """Write the source to a fresh temp dir and run ``args + [filename]`` there."""
    workdir = tempfile.mkdtemp(prefix="codeproof_scan_")
    try:
        Path(workdir, filename).write_text(source_code, encoding="utf-8")
        try:
            completed = subprocess.run(
                [*args, filename], cwd=workdir, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=timeout, env=scrubbed_env(),
            )
        except subprocess.TimeoutExpired:
            return None, "timeout"
        except OSError as error:
            return None, str(error)
        return completed, ""
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def module_version(module: str) -> str | None:
    try:
        completed = subprocess.run([sys.executable, "-m", module, "--version"], capture_output=True,
                                   text=True, timeout=30, env=scrubbed_env())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    text = (completed.stdout or completed.stderr).strip().splitlines()
    return text[0] if text else None
