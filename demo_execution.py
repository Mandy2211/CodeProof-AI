"""Standalone sandbox smoke test for Module 5 (requires Docker + built sandbox image)."""

from backend.execution.runner import FunctionRunner
from backend.execution.sandbox import DockerSandbox, SandboxUnavailableError


EXAMPLES = [
    {
        "name": "Normal execution",
        "code": "def solve(x):\n    return x * 2\n",
        "inputs": {"x": 10},
    },
    {
        "name": "Runtime error",
        "code": "def solve(x):\n    return x / 0\n",
        "inputs": {"x": 10},
    },
    {
        "name": "Infinite loop",
        "code": "def solve(x):\n    while True:\n        pass\n",
        "inputs": {"x": 10},
    },
    {
        "name": "Input mutation",
        "code": "def solve(x):\n    x.sort()\n    return x\n",
        "inputs": {"x": [3, 1, 2]},
    },
    {
        "name": "Syntax error",
        "code": "def solve(x)\n    return x\n",
        "inputs": {"x": 10},
    },
    {
        "name": "Network access blocked",
        "code": (
            "import socket\n"
            "def solve(x):\n"
            "    socket.create_connection(('1.1.1.1', 80), timeout=1)\n"
            "    return x\n"
        ),
        "inputs": {"x": 10},
    },
    {
        "name": "Memory exhaustion",
        "code": "def solve(x):\n    return len(bytearray(1024 * 1024 * 1024))\n",
        "inputs": {"x": 10},
    },
]


def main() -> None:
    sandbox = DockerSandbox()
    try:
        sandbox.check_available()
    except SandboxUnavailableError as error:
        raise SystemExit(str(error))

    runner = FunctionRunner(sandbox)
    for example in EXAMPLES:
        print("\n" + "=" * 50)
        print(example["name"])
        result = runner.run(
            source_code=example["code"],
            entry_point="solve",
            inputs=example["inputs"],
        )
        print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
