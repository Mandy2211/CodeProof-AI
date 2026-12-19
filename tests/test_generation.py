"""Automated tests for Module 2: Multi-LLM Implementation Generation."""

import json
from pathlib import Path
import time
from unittest.mock import MagicMock

import pytest

from backend.generation.code_utils import (
    analyze_python_code,
    count_sloc,
    extract_python_code,
)
from backend.generation.generator import MultiLLMGenerator
from backend.generation.prompts import GENERATION_SYSTEM_PROMPT, build_generation_prompt
from backend.llm.client import LLMClient
from backend.schemas.implementation import CandidateImplementation, ImplementationBatch
from backend.schemas.specification import SoftwareSpecification
from demo import _load_spec_from_file, generate_implementations


def _sample_spec(**overrides) -> SoftwareSpecification:
    data = {
        "title": "Remove Duplicates Preserving Order",
        "original_requirement": "Remove duplicate items from a list while preserving insertion order.",
        "description": "Return a new list with duplicates removed in first-seen order.",
        "task_type": "utility",
        "language": "python",
        "entry_point": "remove_duplicates",
        "parameters": [
            {
                "name": "arr",
                "data_type": "list",
                "description": "Input list of hashable items",
                "required": True,
            }
        ],
        "return_type": "list",
        "return_description": "Deduplicated list preserving original insertion order.",
        "functional_requirements": [
            "Remove duplicate values",
            "Preserve first-seen insertion order",
        ],
        "constraints": ["Do not mutate the input list"],
        "security_requirements": [],
        "behavioural_properties": [
            {
                "property_id": "P001",
                "description": "Output contains no duplicate items",
                "category": "invariant",
                "verification_method": "property_based",
            }
        ],
        "examples": [],
        "allowed_dependencies": [],
        "assumptions": ["Elements are hashable"],
        "unresolved_requirements": [],
        "execution_type": "pure_function",
    }
    data.update(overrides)
    return SoftwareSpecification.model_validate(data)


class TestCodeExtractionAndAnalysis:
    def test_extract_python_code_strips_think_and_markdown_fences(self):
        raw = (
            "<think>Let me think about dict.fromkeys</think>\n"
            "Here is the code:\n"
            "```python\n"
            "def helper():\n"
            "    return 1\n"
            "```\n\n"
            "```python\n"
            "def remove_duplicates(arr):\n"
            "    return list(dict.fromkeys(arr))\n"
            "```\n"
        )
        code = extract_python_code(raw, entry_point="remove_duplicates")
        assert code == "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))"

    def test_extract_python_code_supports_json_wrapped_code(self):
        raw = json.dumps({"code": "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))"})
        code = extract_python_code(raw, entry_point="remove_duplicates")
        assert code.startswith("def remove_duplicates(arr):")

    def test_count_sloc_ignores_blank_lines_and_comments(self):
        verbose = (
            "# Remove duplicates\n"
            "\n"
            "def remove_duplicates(arr):\n"
            "    result = []\n"
            "    seen = set()\n"
            "    for item in arr:\n"
            "        if item not in seen:\n"
            "            seen.add(item)\n"
            "            result.append(item)\n"
            "    return result\n"
        )
        concise = "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))\n"
        assert count_sloc(verbose) == 8
        assert count_sloc(concise) == 2

    def test_analyze_python_code_inspects_ast_imports_and_signature(self):
        code = (
            "from collections import OrderedDict\n"
            "import json\n\n"
            "def remove_duplicates(arr):\n"
            "    return list(OrderedDict.fromkeys(arr))\n"
        )
        analysis = analyze_python_code(
            code,
            expected_entry_point="remove_duplicates",
            expected_parameters=["arr"],
            allowed_dependencies=["collections"],
        )
        assert analysis.syntax_valid is True
        assert analysis.entry_point_present is True
        assert analysis.defined_functions == ["remove_duplicates"]
        assert analysis.entry_point_parameters == ["arr"]
        assert analysis.imports == ["collections", "json"]
        assert analysis.sloc == 4
        assert any("json" in w for w in analysis.warnings)

    def test_analyze_python_code_reports_syntax_error_and_param_mismatch(self):
        bad = analyze_python_code("def remove_duplicates(arr:\n    pass", "remove_duplicates")
        assert bad.syntax_valid is False
        assert bad.syntax_error is not None

        wrong_sig = analyze_python_code(
            "def remove_duplicates(items):\n    return list(dict.fromkeys(items))\n",
            expected_entry_point="remove_duplicates",
            expected_parameters=["arr"],
        )
        assert wrong_sig.syntax_valid is True
        assert wrong_sig.entry_point_present is True
        assert any("Parameter mismatch" in w for w in wrong_sig.warnings)


class TestGenerationPrompts:
    def test_build_generation_prompt_includes_contract_and_rules(self):
        spec = _sample_spec()
        prompt = build_generation_prompt(spec)
        assert "def remove_duplicates(arr: list) -> list:" in prompt
        assert "Preserve first-seen insertion order" in prompt
        assert "Return ONLY valid Python source code." in GENERATION_SYSTEM_PROMPT


class TestMultiLLMGenerator:
    @staticmethod
    def _mock_client(model_name: str, response: str | Exception) -> LLMClient:
        client = MagicMock(spec=LLMClient)
        client.model = model_name
        if isinstance(response, Exception):
            client.generate.side_effect = response
        else:
            client.generate.return_value = response
        return client

    def test_generates_candidates_for_all_three_providers(self):
        spec = _sample_spec()
        clients = {
            "groq": self._mock_client(
                "groq/openai/gpt-oss-120b",
                "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))",
            ),
            "openrouter": self._mock_client(
                "openrouter/recursive/flint-v1.1:free",
                "```python\ndef remove_duplicates(arr):\n    seen = set()\n    return [x for x in arr if not (x in seen or seen.add(x))]\n```",
            ),
            "gemini": self._mock_client(
                "gemini/gemini-3.5-flash-lite",
                "def remove_duplicates(arr):\n    out = []\n    for x in arr:\n        if x not in out:\n            out.append(x)\n    return out",
            ),
        }

        generator = MultiLLMGenerator(clients=clients, parallel=True)
        batch = generator.generate(spec)

        assert isinstance(batch, ImplementationBatch)
        assert batch.successful_count == 3
        assert batch.failed_count == 0
        assert [c.provider for c in batch.candidates] == ["groq", "openrouter", "gemini"]
        assert [c.sloc for c in batch.candidates] == [2, 3, 6]
        assert all(c.syntax_valid and c.entry_point_present for c in batch.candidates)

    def test_isolates_single_provider_failure(self):
        spec = _sample_spec()
        clients = {
            "groq": self._mock_client(
                "groq/openai/gpt-oss-120b",
                "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))",
            ),
            "openrouter": self._mock_client(
                "openrouter/recursive/flint-v1.1:free",
                RuntimeError("429 upstream rate limit"),
            ),
            "gemini": self._mock_client(
                "gemini/gemini-3.5-flash-lite",
                "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))",
            ),
        }

        generator = MultiLLMGenerator(clients=clients, parallel=False)
        batch = generator.generate(spec)

        assert batch.successful_count == 2
        assert batch.failed_count == 1
        failed = [c for c in batch.candidates if c.status == "failed"][0]
        assert failed.provider == "openrouter"
        assert "429 upstream rate limit" in (failed.error or "")

    def test_retries_syntax_or_missing_entry_point_on_same_provider(self):
        spec = _sample_spec()
        retrying_client = MagicMock(spec=LLMClient)
        retrying_client.model = "groq/openai/gpt-oss-120b"
        retrying_client.generate.side_effect = [
            "def wrong_name(arr):\n    return arr",
            "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))",
        ]

        generator = MultiLLMGenerator(
            clients={"groq": retrying_client},
            max_repair_retries=1,
        )
        batch = generator.generate(spec)

        assert batch.successful_count == 1
        assert retrying_client.generate.call_count == 2
        assert batch.candidates[0].entry_point_present is True

    def test_marks_failed_when_repair_exhausted(self):
        spec = _sample_spec()
        bad_client = self._mock_client(
            "gemini/gemini-3.5-flash-lite",
            "def broken(arr:\n    pass",
        )
        generator = MultiLLMGenerator(
            clients={"gemini": bad_client},
            max_repair_retries=1,
        )
        batch = generator.generate(spec)

        assert batch.successful_count == 0
        assert batch.failed_count == 1
        assert batch.candidates[0].status == "failed"
        assert batch.candidates[0].syntax_valid is False

    def test_rejects_invalid_spec_and_empty_provider_config(self, monkeypatch):
        invalid_spec = _sample_spec(execution_type="api_endpoint")
        generator = MultiLLMGenerator(
            clients={
                "groq": self._mock_client(
                    "groq/openai/gpt-oss-120b",
                    "def remove_duplicates(arr):\n    return arr",
                )
            }
        )
        with pytest.raises(ValueError, match="invalid specification"):
            generator.generate(invalid_spec)

        for var in (
            "GROQ_API_KEY",
            "GEMINI_API_KEY",
            "OPENROUTER_API_KEY",
            "GROQ_MODEL",
            "GEMINI_MODEL",
            "OPENROUTER_MODEL",
        ):
            monkeypatch.delenv(var, raising=False)
        with pytest.raises(ValueError, match="No candidate models configured"):
            MultiLLMGenerator()

    def test_initializes_independent_clients_from_env(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
        monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
        monkeypatch.setenv("GEMINI_API_KEY", "AQ.test")
        monkeypatch.setenv("GROQ_MODEL", "groq/openai/gpt-oss-120b")
        monkeypatch.setenv("OPENROUTER_MODEL", "recursive/flint-v1.1:free")
        monkeypatch.delenv("GEMINI_MODEL", raising=False)

        generator = MultiLLMGenerator()
        assert list(generator.clients.keys()) == ["groq", "openrouter", "gemini"]
        assert generator.clients["openrouter"].model == "openrouter/recursive/flint-v1.1:free"
        assert generator.clients["gemini"].model == "gemini/gemini-3.5-flash-lite"
        assert all(client.fallback_models == [] for client in generator.clients.values())

    def test_batch_timeout_isolates_stalled_provider_thread(self):
        spec = _sample_spec()

        def _slow_call(*_args, **_kwargs):
            time.sleep(0.5)
            return "def remove_duplicates(arr):\n    return arr"

        slow_client = MagicMock(spec=LLMClient)
        slow_client.model = "openrouter/recursive/flint-v1.1:free"
        slow_client.generate.side_effect = _slow_call

        fast_client = self._mock_client(
            "groq/openai/gpt-oss-120b",
            "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))",
        )

        generator = MultiLLMGenerator(
            clients={"groq": fast_client, "openrouter": slow_client},
            parallel=True,
            batch_timeout=0.1,
        )
        batch = generator.generate(spec)

        assert batch.successful_count == 1
        assert batch.failed_count == 1
        assert batch.candidates[0].status == "generated"
        assert batch.candidates[1].status == "failed"
        assert "Timed out after" in (batch.candidates[1].error or "")


class TestModule2ArtifactPersistence:
    def test_generate_implementations_and_load_spec_from_file(self, tmp_path: Path):
        spec = _sample_spec()
        spec_file = tmp_path / "spec.json"
        spec_file.write_text(
            json.dumps({"specification": spec.model_dump()}),
            encoding="utf-8",
        )
        loaded_spec = _load_spec_from_file(spec_file)
        assert loaded_spec == spec

        client = MagicMock(spec=LLMClient)
        client.model = "groq/openai/gpt-oss-120b"
        client.generate.return_value = (
            "def remove_duplicates(arr):\n    return list(dict.fromkeys(arr))"
        )
        generator = MultiLLMGenerator(clients={"groq": client})

        result, impl_path = generate_implementations(
            loaded_spec,
            output_dir=tmp_path / "impls",
            generator=generator,
        )
        assert impl_path.exists()
        saved = json.loads(impl_path.read_text(encoding="utf-8"))
        assert saved == result
        assert saved["successful_count"] == 1
        assert saved["candidates"][0]["candidate_id"] == "C001"
        assert isinstance(
            CandidateImplementation.model_validate(saved["candidates"][0]),
            CandidateImplementation,
        )
