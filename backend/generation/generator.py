"""Multi-LLM independent candidate implementation generator."""

import threading
import time

from backend.config import get_provider_models, normalize_model_name
from backend.generation.code_utils import (
    CodeAnalysisResult,
    analyze_python_code,
    extract_python_code,
)
from backend.generation.prompts import GENERATION_SYSTEM_PROMPT, build_generation_prompt
from backend.llm.client import LLMClient
from backend.requirements.validator import SpecificationValidator
from backend.schemas.implementation import CandidateImplementation, ImplementationBatch
from backend.schemas.specification import SoftwareSpecification


def _infer_provider(model: str, index: int) -> str:
    if "/" in model:
        return model.split("/", 1)[0]
    return f"provider_{index + 1}"


class MultiLLMGenerator:
    """Generates independent candidate implementations across all configured LLM providers."""

    def __init__(
        self,
        models: dict[str, str] | list[str] | None = None,
        clients: dict[str, LLMClient] | None = None,
        parallel: bool = True,
        max_repair_retries: int = 1,
        temperature: float = 0.2,
        timeout: float = 25.0,
        max_api_retries: int = 1,
        batch_timeout: float = 45.0,
    ):
        self.parallel = parallel
        self.max_repair_retries = max_repair_retries
        self.batch_timeout = batch_timeout
        self.validator = SpecificationValidator()

        if clients is not None:
            if not clients:
                raise ValueError("At least one LLMClient must be provided")
            self.clients = dict(clients)
        else:
            resolved_models: dict[str, str] = {}
            if models is None:
                resolved_models = get_provider_models()
            elif isinstance(models, dict):
                for provider, model_id in models.items():
                    if model_id and model_id.strip():
                        resolved_models[provider] = normalize_model_name(
                            model_id, provider_hint=provider
                        )
            else:
                for idx, model_id in enumerate(models):
                    if model_id and model_id.strip():
                        norm = normalize_model_name(model_id)
                        provider = _infer_provider(norm, idx)
                        if provider in resolved_models:
                            provider = f"{provider}_{idx + 1}"
                        resolved_models[provider] = norm

            if not resolved_models:
                raise ValueError(
                    "No candidate models configured. Check GROQ_MODEL, OPENROUTER_MODEL, "
                    "GEMINI_MODEL, and provider API keys in .env."
                )

            # Each candidate model uses fallback_models=[] so providers stay independent.
            self.clients = {
                provider: LLMClient(
                    model=model_id,
                    temperature=temperature,
                    fallback_models=[],
                    timeout=timeout,
                    max_api_retries=max_api_retries,
                )
                for provider, model_id in resolved_models.items()
            }

    def _generate_single(
        self,
        candidate_id: str,
        provider: str,
        client: LLMClient,
        spec: SoftwareSpecification,
    ) -> CandidateImplementation:
        start = time.perf_counter()
        base_prompt = build_generation_prompt(spec)
        prompt = base_prompt
        expected_params = [param.name for param in spec.parameters]

        last_code = ""
        last_analysis: CodeAnalysisResult | None = None
        last_error = "No implementation generated"

        for attempt in range(self.max_repair_retries + 1):
            try:
                raw = client.generate(GENERATION_SYSTEM_PROMPT, prompt)
            except Exception as exc:
                elapsed_ms = int((time.perf_counter() - start) * 1000)
                return CandidateImplementation(
                    candidate_id=candidate_id,
                    provider=provider,
                    model=client.model,
                    status="failed",
                    generation_time_ms=elapsed_ms,
                    error=f"{type(exc).__name__}: {exc}",
                )

            code = extract_python_code(raw, entry_point=spec.entry_point)
            analysis = analyze_python_code(
                code,
                expected_entry_point=spec.entry_point,
                expected_parameters=expected_params,
                allowed_dependencies=spec.allowed_dependencies,
            )
            last_code = code
            last_analysis = analysis

            if analysis.syntax_valid and analysis.entry_point_present:
                elapsed_ms = int((time.perf_counter() - start) * 1000)
                return CandidateImplementation(
                    candidate_id=candidate_id,
                    provider=provider,
                    model=client.model,
                    status="generated",
                    code=code,
                    syntax_valid=True,
                    entry_point_present=True,
                    sloc=analysis.sloc,
                    imports=analysis.imports,
                    defined_functions=analysis.defined_functions,
                    entry_point_parameters=analysis.entry_point_parameters,
                    warnings=analysis.warnings,
                    generation_time_ms=elapsed_ms,
                )

            last_error = (
                analysis.syntax_error
                or f"Entry point function '{spec.entry_point}' was not defined"
            )
            if attempt < self.max_repair_retries:
                prompt = (
                    f"{base_prompt}\n\n"
                    f"IMPORTANT: Your previous Python output had an error: {last_error}.\n"
                    f"Return ONLY valid Python source code defining `def {spec.entry_point}(...)`."
                )

        elapsed_ms = int((time.perf_counter() - start) * 1000)
        return CandidateImplementation(
            candidate_id=candidate_id,
            provider=provider,
            model=client.model,
            status="failed",
            code=last_code,
            syntax_valid=last_analysis.syntax_valid if last_analysis else False,
            entry_point_present=last_analysis.entry_point_present if last_analysis else False,
            sloc=last_analysis.sloc if last_analysis else 0,
            imports=last_analysis.imports if last_analysis else [],
            defined_functions=last_analysis.defined_functions if last_analysis else [],
            entry_point_parameters=last_analysis.entry_point_parameters if last_analysis else [],
            warnings=last_analysis.warnings if last_analysis else [],
            generation_time_ms=elapsed_ms,
            error=last_error,
        )

    def generate(self, spec: SoftwareSpecification) -> ImplementationBatch:
        """Generate candidate implementations from all configured providers."""
        validation = self.validator.validate(spec)
        if not validation["valid"]:
            raise ValueError(
                f"Cannot generate implementations for invalid specification: {validation['errors']}"
            )

        items = [
            (f"C{idx:03d}", provider, client)
            for idx, (provider, client) in enumerate(self.clients.items(), start=1)
        ]

        if self.parallel and len(items) > 1:
            results: list[CandidateImplementation | None] = [None] * len(items)
            threads: list[threading.Thread] = []

            for idx, (cid, provider, client) in enumerate(items):
                def _worker(
                    slot: int = idx,
                    c_id: str = cid,
                    prov: str = provider,
                    cli: LLMClient = client,
                ) -> None:
                    results[slot] = self._generate_single(c_id, prov, cli, spec)

                thread = threading.Thread(target=_worker, daemon=True)
                thread.start()
                threads.append(thread)

            deadline = time.monotonic() + self.batch_timeout
            for thread in threads:
                remaining = max(0.0, deadline - time.monotonic())
                thread.join(timeout=remaining)

            candidates = []
            for idx, (cid, provider, client) in enumerate(items):
                res = results[idx]
                if res is not None:
                    candidates.append(res)
                else:
                    candidates.append(
                        CandidateImplementation(
                            candidate_id=cid,
                            provider=provider,
                            model=client.model,
                            status="failed",
                            generation_time_ms=int(self.batch_timeout * 1000),
                            error=(
                                f"Timed out after {self.batch_timeout:.1f}s "
                                "waiting for provider response"
                            ),
                        )
                    )
        else:
            candidates = [
                self._generate_single(cid, provider, client, spec)
                for cid, provider, client in items
            ]

        successful_count = sum(1 for c in candidates if c.status == "generated")
        failed_count = len(candidates) - successful_count

        return ImplementationBatch(
            spec_title=spec.title,
            entry_point=spec.entry_point,
            specification=spec,
            candidates=candidates,
            successful_count=successful_count,
            failed_count=failed_count,
        )
