"""Start the CodeProof AI API + dashboard on http://127.0.0.1:8000 (local only).

The API drives a code-execution sandbox: do not bind it to a public interface.
"""

import argparse
import os
from pathlib import Path

import uvicorn

from backend.api.app import create_app


def main() -> None:
    parser = argparse.ArgumentParser(description="CodeProof AI server")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    os.chdir(Path(__file__).resolve().parent)  # artifact paths are relative to the project root
    uvicorn.run(create_app(), host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
