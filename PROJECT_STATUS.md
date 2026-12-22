# CodeProof AI — Project Status

_Last updated: 2026-12-22_

CodeProof AI is a pipeline that checks code written by LLMs. It turns a plain-language requirement into a structured specification and asks several LLMs to implement it independently. It then builds a reference oracle and a test suite and runs every candidate in an isolated Docker sandbox. Finally it tests each candidate adversarially, analyses structure and quality, simplifies the code under verification, and profiles runtime and memory.

**Test status:** 192 passed, 1 skipped (`pytest -q`, with Docker running and the `codeproof-sandbox:1.0` image built). The skipped test needs SIGALRM, which does not exist on Windows.

---

## 1. Current architecture

```
Requirement text
   │
   ▼
[M1] Requirement extraction ──► SoftwareSpecification  (artifacts/specifications)
   │                                 │  spec hash = sha256(spec.model_dump_json())
   ▼                                 │  links every later artifact to this spec
[M2] Multi-LLM generation ──► ImplementationBatch  (artifacts/implementations)
   │
[M3] Oracle: reference implementation + behavioural properties + LLM review
   │                                         ──► OracleBundle (artifacts/oracles)
[M4] Test suite: LLM plan + Hypothesis + boundary cases, domain-validated
   │                                         ──► TestSuite (artifacts/test_suites)
   ▼
[M5] Docker sandbox execution (candidates + reference, properties)
   │                                         ──► ExecutionReport (artifacts/executions)
   ├──► [M6] Differential & adaptive adversarial testing ──► AdversarialReport
   ├──► [M7] AST / complexity / lint / redundancy analysis ──► QualityEvaluation
   │
   ▼
[M8] Verification-guided simplification (uses M5, M6, M7) ──► SimplificationEvaluation
   │
   ▼
[M9] Runtime & memory profiling (originals, accepted rewrites, reference)
                                             ──► PerformanceEvaluation
   │
   ▼
[M10] Security analysis (pending)  ──►  [M11] Final ranking (pending)
```

**Principles that apply across the pipeline**
- Every artifact is a Pydantic v2 model saved as JSON under `artifacts/<kind>/<uuid>.json`. Each module checks the spec hash before it uses an artifact from an earlier module.
- All untrusted code (candidates, reference, properties, rewrites) runs only inside the sandbox, never on the host.
- LLM access goes through `backend/llm/client.py` (LiteLLM), with fallback models drawn from `backend/config.py`.
- Each module has a `demo_*.py` command-line script. Modules take their inputs from saved artifacts (`backend/pipeline_io.py`).

---

## 2. Completed modules

| # | Module | Package | Demo | Tests |
|---|--------|---------|------|-------|
| 1 | Dynamic Requirement Intelligence (spec extraction) | `backend/requirements` | `demo.py` | `test_requirements.py` (28) |
| 2 | Multi-LLM independent candidate generation | `backend/generation` | `demo.py --spec-file` | `test_generation.py` (14) |
| 3 | Oracle (reference + properties + reviewer) | `backend/oracle` | `demo_oracle.py` | `test_oracle.py` (18) |
| 4 | Dynamic test suite (LLM plan, Hypothesis, boundaries) | `backend/testing` | `demo_tests.py` | `test_testing.py` (18) |
| 5 | Isolated Docker execution engine | `backend/execution`, `sandbox/` | `demo_execution.py`, `demo_pipeline.py` | `test_execution.py` (29) |
| 6 | Differential & adaptive adversarial testing | `backend/adversarial` | `demo_adversarial.py` | `test_adversarial.py` (24) |
| 7 | AST & structural complexity analysis | `backend/quality` | `demo_quality.py`, `demo_evaluation.py` (M6+M7) | `test_quality.py` (19) |
| 8 | Verification-guided code simplification | `backend/simplification` | `demo_simplification.py` | `test_simplification.py` (21) |
| 9 | Runtime & memory performance analysis | `backend/performance` | `demo_performance.py` | `test_performance.py` (16) |

Test counts are test functions per file. Tests marked `docker` need the sandbox image.

**Git state:** Modules 1–5 are committed (`38c77e0`). Modules 6–9 and the Module 8/9 changes to `sandbox/worker.py`, `backend/schemas/execution.py` and `backend/execution/runner.py` are **not committed yet**.

### Module summaries
- **M5 Execution:** one container per run, with `--network none`, a read-only root, `--cap-drop ALL`, `no-new-privileges`, non-root user 10001, memory/CPU/pids limits, a tmpfs, and `--pull never`. The worker enforces a SIGALRM timeout inside the container and the host enforces a hard timeout. Exit code 137 is reported as `resource_limit`. The modes are `execute`, `property` and `profile` (profile was added for M9).
- **M6 Adversarial:** differential testing against the reference. It mutates inputs to fuzz, has an LLM generate targeted inputs, shrinks failing inputs greedily, and re-runs them to confirm they reproduce. Each failure gets one of three confidence levels:
  - `confirmed`: a verified example, or a reviewed property that the reference passes
  - `suspected`: disagrees with the reference on a valid input
  - `inconclusive`: anything else

  The comparison policies are `exact`, `unordered` and `numeric_tolerance` (picked automatically for float return types).
- **M7 Quality:** AST metrics, Radon complexity and SLOC (docstrings excluded), Ruff lint via `python -m ruff`, and custom redundancy rules RED001–RED005. Verbosity is measured only against peers that M6 found reliable.
- **M8 Simplification:**
  - Starts from opportunities in M7's findings and proposes two kinds of rewrite: conservative AST transforms and one LLM rewrite per candidate.
  - Each rewrite goes through four gates in order:
    1. static validation (signature, imports, disallowed operations)
    2. structural improvement (SLOC and max CC must not get worse)
    3. a dynamic regression suite: user examples, counterexamples, baseline records, adaptive inputs, and **10 holdout inputs never shown to the LLM**; output, `input_mutated` and the final input state must all match
    4. property re-checks
  - The outcome is `provisionally_accepted`, `rejected` or `inconclusive`. Performance and security checks stay `None` until M9 and M10 are wired in.
- **M9 Performance:**
  - Scales one dimension (list > string > integer) over workload families: list resampled/distinct/sorted, string random/repeated, integer value.
  - Profiles inside the sandbox: warm-up runs, timed repetitions with GC disabled, then a separate tracemalloc run for peak memory.
  - Fits growth models O(1)…O(n³) with NumPy and constrained least squares, chosen by leave-one-out error in log space.
  - Compares speedup between rewrites and their parents, and checks outputs against the reference.
  - Treats implementations that disagree with the reference, or have M6 failures, as ineligible to be named "fastest".

---

## 3. Pending modules

The guides for these have not arrived yet. Their scope is inferred from references in the existing code.

| # | Module | Notes |
|---|--------|-------|
| 10 | Security analysis | M8 already leaves `checks["security_verified"] = None` for this module to fill in. |
| 11 | Final ranking / selection | M7 and `demo_evaluation.py` say ranking is done here. It should combine M6 reliability, M7 quality, M8 accepted rewrites, M9 performance and M10 security. |
| 12+ | Unknown | To be defined by later guides. |

---

## 4. Important implementation decisions

1. **Never add fields to `SoftwareSpecification`.** The spec hash is sha256 of its JSON, so any schema change breaks every saved artifact chain.
2. **Sandbox only.** Do not expose the sandbox as a public arbitrary-code execution service. Run it only in disposable environments that hold no sensitive data.
3. **Image is not pulled.** `--pull never` means the image must be built locally. Rebuild it after any change to `sandbox/worker.py`.
4. **Evidence comes before verdicts.** Metrics are `None` when there is no verified evidence, rather than a misleading 0 or 100%. A disagreement with the reference on an unverified input is never called confirmed.
5. **The reference is not ground truth.** M6 marks a property violation inconclusive if the reference also fails it. M8 flags `possible_repair` when a rewrite departs from the original but matches the reference.
6. **Holdout tests stay unseen.** The LLM rewrite prompt in M8 includes counterexamples only, never test inputs.
7. **Rewrites must preserve behaviour, including bugs.** M8 checks equivalence with the original candidate, not correctness.
8. **Property baseline.** If M5 has no property history for a candidate, M8 first runs the properties on the original and re-checks only those it passed.
9. **Profiling is honest about noise.**
   - M9 uses `PROFILING_CONFIG` (CPU 1.0, 256 MB, 20 s) because the default 0.5 CPU gave unstable p95.
   - Runtimes below 0.01 ms produce no speedup and no fastest ranking.
   - The estimator needs at least 5 sizes spanning at least 10x.
   - Fits that are close, or where the fit disagrees with the log-log slope, are marked `ambiguous` instead of being picked silently.
10. **Failures stay visible.** In M9 a timeout counts as a regression. After a timeout or resource limit, the larger sizes in that family are skipped and labelled `skipped_after_<status>`.
11. **Memory is measured inside the sandbox** (tracemalloc peak), not with host-side psutil, which would only measure the docker CLI process.
12. **Pydantic list copying.** Pydantic copies lists at construction, so engines that fill results step by step assign the live lists at the end of the run (see the M6 `AdaptiveRunResult` fix).

---

## 5. File structure and dependencies

```
codeproof/
├── backend/
│   ├── config.py              # .env loading, provider/model resolution, fallbacks
│   ├── llm/client.py          # LiteLLM wrapper (generate_json, retries, fallbacks)
│   ├── pipeline_io.py         # load_* helpers for saved artifacts, candidate args
│   ├── schemas/               # Pydantic models, one file per module's artifacts
│   │   specification, implementation, oracle, test_suite, execution,
│   │   adversarial, quality, simplification, performance
│   ├── requirements/          # M1  extractor, prompts, validator
│   ├── generation/            # M2  generator, prompts, code_utils
│   ├── oracle/                # M3  reference_generator, property_generator, reviewer, validator, builder
│   ├── testing/               # M4  planner, strategies (Hypothesis), boundary, validator, builder
│   ├── execution/             # M5  sandbox (DockerSandbox), runner, property_runner, orchestrator
│   ├── adversarial/           # M6  comparator, differential, mutator, targeted_generator,
│   │                          #     minimizer, corroborator, metrics, engine
│   ├── quality/               # M7  ast_analyzer, complexity, lint_analyzer, redundancy, analyzer, comparison
│   ├── simplification/        # M8  opportunity_detector, ast_transformer, validator, generator,
│   │                          #     regression_suite, verifier, comparator, engine
│   └── performance/           # M9  input_scaler, profiler, complexity_estimator, comparator, engine
├── sandbox/
│   ├── Dockerfile             # image codeproof-sandbox:1.0
│   └── worker.py              # in-container runner: execute / property / profile modes
├── tests/                     # pytest; fakes.py runs the real worker in-process (FakeSandbox, FakeLLMClient)
├── artifacts/                 # saved JSON (git-ignored, .gitkeep only)
│   specifications, implementations, oracles, test_suites, executions,
│   adversarial_reports, quality_reports, simplification_reports, performance_reports
├── demo*.py                   # one CLI per module (see table above)
├── requirements.txt
└── pyproject.toml             # pytest config, "docker" marker
```

**Python dependencies** (`requirements.txt`): `pydantic>=2`, `litellm>=1`, `python-dotenv>=1`, `pytest>=8`, `hypothesis>=6,<7`, `radon>=6,<7`, `numpy>=1.26`, `ruff>=0.4`.

**External requirements:** Docker (tested on Docker Desktop 28 on Windows) and API keys in `.env` for at least one provider (Groq / Gemini / OpenRouter / …). Optional model overrides are `SPEC_MODEL`, `REFERENCE_MODEL`, `PROPERTY_MODEL`, `REVIEWER_MODEL`, `GROQ_MODEL`, `GEMINI_MODEL` and `OPENROUTER_MODEL`.

**Module dependency chain:** M2→M1; M3→M1; M4→M1, M3; M5→M2–M4; M6→M5; M7→M2 (optional M6 for eligible peers); M8→M5, M7 (optional M6); M9→M2–M4 (optional M6, M8).

---

## 6. Known bugs and limitations

**Environment**
- The SIGALRM timeout test is skipped on Windows. Timeouts inside the container still work, because the container runs Linux.
- Docker sometimes reports the image as unavailable while it is starting up, and the Docker tests are then *skipped* rather than failed. Re-run once Docker is ready, and check skip reasons with `pytest -rs`.
- `PytestCollectionWarning` for the `TestSuite` schema class is harmless; pytest only mistakes it for a test class because of its name.
- Calls to the real LLM in M8 (rewrite), M6 (targeted generator) and M1–M4 use API quota. The M8 LLM path has only been tested with a fake client.

**Module 6**
- Mutation fuzzing and minimization are greedy and heuristic. Without verified expected outputs, most disagreements can only be `suspected` or `inconclusive`.

**Module 8**
- AST transforms are deliberately few: boolean if/else returns, and inlining a variable that is assigned and immediately returned. Identical branches are never merged.
- `ast.unparse` drops comments and reformats code (for example, it adds redundant parentheses).
- An accepted rewrite is only *provisionally* accepted. Equivalence is shown on a finite test set, not proven, and the performance and security gates are still `None`.
- At most one LLM rewrite is attempted per candidate, with no repair loop.

**Module 9**
- Only one dimension is scaled. Functions that take only bounded integers (for example `calculate_invoice`, where `discount` is 0–100) get too few sizes for a growth estimate. Nested structures, dicts and multi-dimensional growth are not supported.
- Timings depend on the environment (Docker Desktop VM) and are noisy. At ±15% noise, about 30–40% of fits are marked ambiguous. At ±30% noise, a few silently wrong fits were seen in simulation.
- Memory is the peak of Python allocations traced by tracemalloc, not total process memory, and C-extension allocations are not counted.
- Repeated calls assume the function is deterministic and stateless.

**General**
- Comparison is by output only. Side effects other than input mutation (files, globals, printing) are not compared.
- `MAX_SOURCE_BYTES = 200000` limits the source size M7 will analyse.

---

## 7. Next implementation steps

1. **Commit Modules 6–9** once reviewed. This includes the changes to the worker, the execution schema and the runner.
2. **Module 10, Security analysis:** scan candidates and rewrites (for example with static rules and dangerous-API detection, and possibly Bandit). Fill M8's `security_verified` check and make insecure implementations ineligible.
3. **Wire M9 back into M8:** mark a rewrite `performance_verified` when it shows no runtime or memory regression against its parent on the shared workloads.
4. **Module 11, Final ranking:** combine M6 reliability (hard gate), M10 security (hard gate), M7 quality, M8 accepted rewrites and M9 performance into a ranked, explained recommendation.
5. **An end-to-end pipeline command** that chains M1→M11 from one requirement, reusing saved artifacts where the spec hash matches.
6. **Possible improvements:**
   - an M8 repair loop that feeds regression failures back to the LLM
   - more AST transforms
   - multi-dimension and dict scaling in M9
   - more profiling repetitions when a fit is ambiguous
