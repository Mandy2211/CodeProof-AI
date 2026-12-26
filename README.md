# CodeProof AI

**Evidence-based verification and ranking of LLM-generated code.**

CodeProof AI takes a plain-language software requirement and asks several large language models to implement it independently. It then decides, from reproducible evidence, which implementation (if any) should be trusted.

Every candidate goes through the same steps:
- execution in an isolated Docker sandbox, against an independent oracle;
- adversarial testing;
- structural analysis;
- simplification under verification;
- runtime and memory profiling;
- security checks.

A recommendation is made only when a candidate passes the correctness, security and evidence gates. CodeProof never forces a winner.

> **Status:** Modules 1–11 (the full verification pipeline) are complete. The FastAPI server (Module 12) and React dashboard (Module 13) have working first versions. Test suite: **240 passed, 1 skipped**. See [PROJECT_STATUS.md](PROJECT_STATUS.md) for detail and the roadmap.

---

## Table of contents

- [Why CodeProof](#why-codeproof)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Usage](#usage)
  - [Web dashboard](#web-dashboard)
  - [Command line](#command-line)
  - [REST API](#rest-api)
- [Understanding the results](#understanding-the-results)
- [Security model](#security-model)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)

---

## Why CodeProof

LLM-generated code often looks right and passes a few happy-path tests, yet fails on edge cases, hides security problems, or is far more complex than it needs to be. Asking another LLM whether the code is correct does not solve this.

CodeProof follows one rule: **LLMs propose; reproducible checks decide.**

- **Independent oracle.** A reference implementation and executable properties are built separately from the candidates. A disagreement with the reference alone is only *suspected*. A failure is *confirmed* only by a user-provided example, a reviewed property, or an explicit requirement.
- **Gates before scores.** No speed or brevity score can make up for a confirmed correctness or security failure.
- **Noise awareness.** Runtime and memory differences inside the measurement noise count as ties, not wins.
- **Reproducibility.** Every evaluation is saved with its sources, tests, reports, counterexamples, environment details and a sha256 manifest.

---

## How it works

```
Requirement text
   │
   ▼
[M1]  Requirement extraction ───────► SoftwareSpecification  (spec hash links every artifact)
   │
   ├─► [M2] Multi-LLM generation ───► candidate implementations
   ├─► [M3] Oracle ─────────────────► reference implementation + executable properties
   └─► [M4] Test suite ─────────────► LLM-planned, Hypothesis and boundary tests
   │
   ▼
[M5]  Docker sandbox execution ─────► ExecutionReport
   ├─► [M6] Differential & adaptive adversarial testing
   └─► [M7] Structural analysis (AST, complexity, lint, redundancy)
   │
   ▼
[M8]  Verification-guided simplification (rewrites must preserve behaviour; holdout tests)
[M9]  Runtime & memory profiling (originals, accepted rewrites, reference)
[M10] Security verification (threat model, scanners, validated dynamic tests, regression)
   │
   ▼
[M11] Gates ─► noise-aware Pareto frontier ─► weighted preference score
      ─► deterministic recommendation + reproducible evidence bundle
   │
   ▼
[M12] FastAPI (background jobs, re-ranking) ─► [M13] React dashboard
```

| # | Module | Package | What it does |
|---|--------|---------|--------------|
| 1 | Requirement extraction | `backend/requirements` | Turns free text into a structured, hashed `SoftwareSpecification`. |
| 2 | Multi-LLM generation | `backend/generation` | Asks several providers and models for independent implementations. |
| 3 | Oracle | `backend/oracle` | Builds a reference implementation and executable properties, with an LLM review step. |
| 4 | Test suite | `backend/testing` | Creates LLM-planned tests, Hypothesis property tests and boundary tests, then validates the inputs. |
| 5 | Execution engine | `backend/execution`, `sandbox/` | Runs every candidate in a locked-down Docker container. |
| 6 | Adversarial testing | `backend/adversarial` | Differential testing against the reference, targeted inputs, and minimized counterexamples. |
| 7 | Structural analysis | `backend/quality` | Measures SLOC, cyclomatic complexity, lint findings and redundancy. |
| 8 | Verified simplification | `backend/simplification` | Produces shorter rewrites and accepts one only if it behaves identically, including on unseen holdout tests. |
| 9 | Performance & memory | `backend/performance` | Profiles across workload sizes and estimates growth, with a measurement noise floor. |
| 10 | Security verification | `backend/security` | Threat model, Bandit, AST rules, optional Semgrep and pip-audit, validated dynamic security tests, and rewrite regression checks. |
| 11 | Ranking & evidence | `backend/ranking`, `backend/evidence` | Gates, Pareto frontier, scoring, recommendation, and the reproducible report. |
| 12 | REST API | `backend/api` | Runs the pipeline as background jobs, re-ranks, and serves reports. |
| 13 | Dashboard | `frontend/` | A React interface for starting, monitoring and exploring evaluations. |

Every stage saves its output as a Pydantic v2 model in JSON. Any stage can start from a saved artifact instead of calling an LLM, so expensive steps never need repeating.

---

## Quick start

### Prerequisites

| Requirement | Version | Needed for |
|---|---|---|
| Python | 3.11+ | Backend |
| Docker Desktop / Docker Engine | 24+ | Sandboxed execution (required) |
| Node.js | 18+ | Rebuilding the dashboard only |
| LLM API key | at least one provider | Stages that call an LLM (M1–M4 and, optionally, M6/M8/M10) |

### 1. Clone and install

```bash
git clone https://github.com/Mandy2211/CodeProof-AI.git
cd CodeProof-AI

python -m venv venv
# Windows (PowerShell)
.\venv\Scripts\Activate.ps1
# macOS / Linux / Git Bash
source venv/bin/activate        # Git Bash on Windows: source venv/Scripts/activate

pip install -r requirements.txt
```

### 2. Build the sandbox image

```bash
docker build -t codeproof-sandbox:1.0 ./sandbox
```

Containers start with `--pull never`, so this image must exist locally. Rebuild it whenever `sandbox/worker.py` changes.

### 3. Configure API keys

```bash
cp .env.example .env    # then fill in at least one provider key
```

See [Configuration](#configuration).

### 4. Build the dashboard and start the server

```bash
cd frontend
npm install
npm run build
cd ..

python run_server.py
```

Open **http://127.0.0.1:8000**.

### 5. Check the installation

```bash
pytest -q
```

Docker must be running for the sandbox tests.

---

## Configuration

Settings are read from `.env` with `python-dotenv`. `.env.example` lists every option.

| Variable | Purpose |
|---|---|
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY` | Provider keys. At least one is required for LLM stages. |
| `SPEC_MODEL` | Model used for requirement extraction (M1). |
| `GROQ_MODEL`, `GEMINI_MODEL`, `OPENROUTER_MODEL` | Models used for candidate generation (M2) and as fallbacks. |
| `REFERENCE_MODEL`, `PROPERTY_MODEL`, `REVIEWER_MODEL` | Oracle models (M3). An independent reviewer is used when one is available. |
| `TEST_MODEL`, `TEST_SEED`, `RANDOM_TEST_COUNT` | Test-suite generation (M4). |

All LLM calls go through `backend/llm/client.py`, which uses [LiteLLM](https://github.com/BerriAI/litellm) with fallback models.

> Never commit `.env`. It is listed in `.gitignore`.

**Ranking policy.** This can be set per run from the CLI, API or dashboard.

| Setting | Default | Meaning |
|---|---|---|
| `weights` | runtime 0.35, memory 0.20, SLOC 0.25, complexity 0.20 | Preference weights. They must sum to 1. |
| `minimum_verified_tests` | 10 | Below this, a candidate is held as *insufficient evidence*. |
| `require_performance` / `require_security` | `true` | Whether missing metrics block eligibility. |
| `hold_suspected_failures` | `true` | Whether suspected failures send a candidate to review. |

The presets are `balanced`, `speed`, `memory` and `simplicity`.

---

## Usage

### Web dashboard

Run `python run_server.py` and open http://127.0.0.1:8000.

- **Home:** start an evaluation, either from a new requirement or from saved artifacts. The dropdowns show only artifacts whose spec hash matches. Toggles control whether M6, M8 and M10 use an LLM. Past jobs and evaluations are listed here too.
- **Job view:** a live progress bar, the stage list and a log. Jobs can be cancelled between stages.
- **Evaluation:** six tabs, each with a deep link at `#/evaluation/<id>/<tab>`.

| Tab | Contents |
|---|---|
| Overview | Recommendation, comparison table with gate reasons, Pareto scatter, runtime chart |
| Ranking | Presets, weight sliders and policy controls, with instant re-ranking from saved evidence |
| Security | Threat model, per-candidate decisions, scanner runs, findings, regressions |
| Evidence | Failure explorer: input, minimized input, expected versus actual output, provenance |
| Code | Source viewer, with rewrites shown side by side against their original |
| Details | Research metrics, environment, warnings, limitations, artifact list |

The dashboard follows the OS light or dark theme. Status is always shown with an icon and a label, never by color alone.

For frontend development, run `cd frontend && npm run dev`. This starts Vite with an `/api` proxy to the running server.

### Command line

Each module has a demo CLI. `demo_full.py` runs the whole pipeline.

```bash
# Full pipeline from a requirement (calls LLMs for M1–M4)
python demo_full.py --requirement "Write a function that removes duplicate invoices ..."

# Full pipeline from saved artifacts, with no LLM calls at all
python demo_full.py \
  --spec-file artifacts/specifications/<id>.json \
  --implementations-file artifacts/implementations/<id>.json \
  --oracle-file artifacts/oracles/<id>.json \
  --suite-file artifacts/test_suites/<id>.json \
  --no-llm

# Ranking policy options
python demo_full.py ... --min-verified-tests 5 \
  --weights '{"median_runtime_ms":0.5,"peak_memory_kb":0.1,"sloc":0.2,"cyclomatic_complexity":0.2}'
```

| Script | Stage |
|---|---|
| `demo.py` | M1 requirement extraction; M2 generation with `--spec-file` |
| `demo_oracle.py`, `demo_tests.py` | M3 oracle, M4 test suite |
| `demo_execution.py`, `demo_pipeline.py` | M5 sandbox execution |
| `demo_adversarial.py` | M6 adversarial testing |
| `demo_quality.py`, `demo_evaluation.py` | M7 structural analysis |
| `demo_simplification.py` | M8 verified simplification |
| `demo_performance.py` | M9 profiling |
| `demo_security.py` | M10 security. Options: `--no-llm`, `--dismiss RULE[@CANDIDATE]=REASON`, `--manual-review-blocks` |
| `demo_full.py` | M5–M11 end to end (M1–M4 too when given `--requirement`) |

Run any script with `--help` for its full options.

### REST API

The API binds to **127.0.0.1:8000** only. Interactive docs are at http://127.0.0.1:8000/docs.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Sandbox, LLM provider and scanner availability |
| GET | `/api/config` | Default weights and presets |
| GET | `/api/artifacts` | Saved artifacts and their spec hashes |
| POST | `/api/evaluations` | Start an evaluation job (returns `202`) |
| GET | `/api/jobs` · `/api/jobs/{id}` | List jobs · job status, progress and log |
| POST | `/api/jobs/{id}/cancel` | Request cooperative cancellation |
| GET | `/api/evaluations` · `/api/evaluations/{id}` | List evaluations · final report |
| GET | `/api/evaluations/{id}/reports/{name}` | One module's report |
| POST | `/api/evaluations/{id}/rerank` | Re-rank from saved evidence (no new execution or LLM calls) |

Start an evaluation from saved artifacts:

```bash
curl -X POST http://127.0.0.1:8000/api/evaluations \
  -H "Content-Type: application/json" \
  -d '{
        "spec_id": "<32-hex>", "implementations_id": "<32-hex>",
        "oracle_id": "<32-hex>", "suite_id": "<32-hex>",
        "use_llm": {"adversarial": false, "simplification": false, "security": false},
        "run_performance": true,
        "ranking": {"minimum_verified_tests": 10}
      }'
```

Re-rank with different preferences:

```bash
curl -X POST http://127.0.0.1:8000/api/evaluations/<id>/rerank \
  -H "Content-Type: application/json" \
  -d '{"weights": {"median_runtime_ms":0.6,"peak_memory_kb":0.1,"sloc":0.15,"cyclomatic_complexity":0.15}}'
```

Only one job runs at a time, because the sandbox is the bottleneck. Jobs are saved to `artifacts/jobs/`.

---

## Understanding the results

### Evidence levels

| Level | Meaning |
|---|---|
| **confirmed** | Reproduced against an independent source of truth: a user example, a reviewed property the reference also passes, or an explicit requirement with a validated expectation. |
| **suspected** | Disagrees with the reference implementation only, or comes from a static scanner or an inferred security property. It needs human review. |
| **inconclusive** | Errors, timeouts, or missing tools prevented a verdict. |

### Eligibility gates (applied in order)

| Gate | Outcome | Trigger |
|---|---|---|
| Correctness | `rejected` | Confirmed functional failure, or a rewrite rejected by M8 |
| Correctness | `review_required` | Disagrees with the reference on valid inputs, or output mismatch during profiling |
| Security | `rejected` / `review_required` / `insufficient_evidence` | Security decision `failed` / `review_required` / `inconclusive` or missing |
| Evidence | `insufficient_evidence` | Too few verified tests, incomplete workloads, or missing metrics |

### Security decisions

1. `failed` if there is any confirmed violation.
2. Otherwise `review_required` if there is a suspected high or critical finding.
3. Otherwise `inconclusive` if a mandatory scanner is missing or an explicit security property could not be checked.
4. Otherwise `passed_scoped_checks`. This means the candidate passed *the checks that were run*. It is not a guarantee of security.

### Ranking

- **Pareto frontier.** Runtime differences within max(5%, 0.01 ms) and memory differences within max(5%, 1 KB) count as ties.
- **Score.** Min-max normalization over eligible candidates only, followed by the weighted sum. Correctness and security are never score dimensions; they are gates.
- **Order.** Pareto-optimal candidates first, then score, then a stable tie-break.
- **Recommendation.** Generated deterministically, with no LLM. It lists the reasons, the trade-offs and improvements over the original. If nothing is eligible, no recommendation is made.

### Output artifacts

Each evaluation writes a self-contained bundle:

```
artifacts/evaluations/<evaluation_id>/
├── specification.json
├── candidates/            # source of every original and accepted rewrite (*.py)
├── oracle/                # reference.py and oracle.json
├── tests/                 # the test suite used
├── reports/               # every module report
├── counterexamples.json   # concrete failure evidence
├── final_report.json      # ranking, recommendation, evidence, research metrics, environment
└── manifest.json          # sha256 of every file
```

A copy of the final report is also written to `artifacts/final_reports/<evaluation_id>.json`.

---

## Security model

CodeProof **executes untrusted, machine-generated code**. It is built for local research use.

- **Sandbox.** Every execution runs in Docker with `--network none`, `--read-only`, `--cap-drop ALL`, a non-root user (UID 10001), CPU, memory and time limits, and `--pull never`.
- **Local only.** The API binds to `127.0.0.1`. **Do not expose it as a public service.** It is effectively an arbitrary-code-execution endpoint. Run it in a disposable environment that holds no sensitive data.
- **The LLM is not the authority.** LLMs propose threat models, tests and rewrites. Verdicts come from execution and deterministic rules.
- **Scanner hygiene:**
  - Bandit runs with `--ignore-nosec`, so generated code cannot silence it.
  - Semgrep uses only local rules and never downloads any.
  - pip-audit never installs anything.
  - Scanners run with credentials removed from their environment.
  - Dependencies requested by generated code are never installed.
- **Input handling.** All IDs are generated internally as 32-character hex strings, and user input is never used as a file path. Reports are passed through credential redaction before the API returns them.
- **Holdout tests.** The rewriting LLM never sees the full evaluation suite.

---

## Project structure

```
codeproof/
├── backend/
│   ├── config.py               # provider and model configuration
│   ├── llm/client.py           # LiteLLM wrapper with JSON output and fallbacks
│   ├── pipeline.py             # M1–M11 orchestration and final-report assembly
│   ├── pipeline_io.py          # artifact loading and saving
│   ├── schemas/                # Pydantic v2 models for every artifact
│   ├── requirements/           # M1
│   ├── generation/             # M2
│   ├── oracle/                 # M3
│   ├── testing/                # M4
│   ├── execution/              # M5: sandbox, runners, orchestrator
│   ├── adversarial/            # M6
│   ├── quality/                # M7
│   ├── simplification/         # M8
│   ├── performance/            # M9
│   ├── security/               # M10: threat model, scanners, dynamic tester, engine
│   ├── ranking/                # M11: aggregator, gates, pareto, scorer, recommendation
│   ├── evidence/               # M11: evidence collector, reproducibility, report generator
│   └── api/                    # M12: FastAPI app and job manager
├── frontend/                   # M13: React + Vite dashboard (dist/ is served by FastAPI)
├── sandbox/                    # Dockerfile and worker.py (function, property and profile modes)
├── tests/                      # pytest suite; fakes.py has FakeSandbox and FakeLLMClient
├── artifacts/                  # generated outputs (git-ignored)
├── demo*.py                    # per-module CLIs
├── run_server.py               # API and dashboard on http://127.0.0.1:8000
├── requirements.txt
├── pyproject.toml              # pytest configuration
└── PROJECT_STATUS.md           # detailed status, design decisions, roadmap
```

**Python dependencies:** pydantic, litellm, python-dotenv, pytest, hypothesis, radon, numpy, ruff, bandit, pip-audit, fastapi, uvicorn, httpx. Semgrep is optional.
**Frontend dependencies:** React 18, Vite 5.

---

## Testing

```bash
pytest -q                    # full suite (Docker running, sandbox image built)
pytest -q -m "not docker"    # skip the Docker integration tests
pytest tests/test_ranking.py -v
```

- LLM paths are tested with deterministic fake clients (`tests/fakes.py`), so the suite makes **no API calls** and costs nothing.
- `FakeSandbox` runs the real sandbox worker in-process, for fast unit tests.
- Tests marked `docker` exercise real containers.
- On Windows, one test that needs `SIGALRM` is skipped.

---

## Limitations

- `passed_scoped_checks` is not proof of security. Threat models can be incomplete. Dynamic checks see return values and exceptions, not side effects.
- Without an LLM, security verification is mostly static, and explicit security requirements are listed for manual review.
- Small verified-test counts hold candidates at the default threshold of 10. This is deliberate, and the threshold can be changed.
- Profiling scales one input dimension. Microsecond-scale functions all tie on runtime.
- Rankings are relative to the candidates in one evaluation. Scores cannot be compared across evaluations.
- Job cancellation takes effect between stages only.
- The dashboard has no automated UI tests yet.

The full list is in [PROJECT_STATUS.md § 6](PROJECT_STATUS.md#6-known-bugs-and-limitations).

---

## Roadmap

- A real-provider evaluation of the security prompts on security-relevant requirements.
- Using performance (M9) in the simplification acceptance check (M8).
- Streaming per-stage engine progress into job logs, and cancellation inside long stages.
- **Module 14:** a benchmark suite of requirements, random versus adaptive testing at equal budgets, ablation studies, and research metrics aggregated across evaluations.
- Dashboard: UI tests, per-workload-family charts, and a reviewer workflow for dismissing findings.

---

## Contributing

1. Create a feature branch from `master`.
2. Add or update tests for every behaviour change, and keep `pytest -q` green.
3. Keep these invariants:
   - **Never add fields to `SoftwareSpecification`.** Its hash links every artifact.
   - Keep the evidence-level rules (*suspected* versus *confirmed*) and the gates-before-scores ordering.
   - Never weaken the sandbox flags or the scanner hygiene rules.
   - Write JSON files with `encoding="utf-8"`.
4. Rebuild the sandbox image after any change to `sandbox/worker.py`.
5. Update [PROJECT_STATUS.md](PROJECT_STATUS.md) when a module or the plan changes.
