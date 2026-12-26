# CodeProof AI — Project Status

_Last updated: 2026-12-26_

CodeProof AI checks code written by LLMs. It turns a plain-language requirement into a structured specification and asks several LLMs to implement it independently. It then builds a reference oracle and a test suite, runs every candidate in an isolated Docker sandbox, and tests the candidates adversarially. It also analyses their structure, simplifies them under verification, profiles runtime and memory, and verifies security. Finally it recommends an implementation, but only when the evidence supports one.

A FastAPI server runs the whole pipeline as background jobs and serves a React dashboard.

**Test status:** 240 passed, 1 skipped (`pytest -q`, with Docker running and the `codeproof-sandbox:1.0` image built). The skipped test needs SIGALRM, which does not exist on Windows.

**Progress:** Modules 1–11 are complete. Module 12 (FastAPI) and Module 13 (dashboard) have a working first version. Module 14 is pending.

---

## 1. Current architecture

```
Requirement text ──► [M1] SoftwareSpecification ── spec hash = sha256(spec JSON) links every artifact
   ▼
[M2] Multi-LLM generation ──► ImplementationBatch
[M3] Oracle: reference + executable properties + LLM review ──► OracleBundle
[M4] Test suite: LLM plan + Hypothesis + boundaries ──► TestSuite
   ▼
[M5] Docker sandbox execution ──► ExecutionReport
   ├─► [M6] Differential & adaptive adversarial testing ──► AdversarialReport
   ├─► [M7] AST / complexity / lint / redundancy ──► QualityEvaluation
   ▼
[M8] Verification-guided simplification ──► SimplificationEvaluation (accepted rewrites)
   ▼
[M9] Runtime & memory profiling (originals + accepted rewrites + reference) ──► PerformanceEvaluation
[M10] Security: threat model, Bandit/AST/dependency scans, validated dynamic tests,
      regression versus original ──► SecurityEvaluation
   ▼
[M11] Gates (correctness → security → evidence) → Pareto frontier → preference score
      → deterministic recommendation + reproducible evidence ──► RankingReport, FinalReport
   ▼
[M12] FastAPI (background jobs, re-ranking)  ──►  [M13] React dashboard
```

`backend/pipeline.py` chains M1–M11. Any stage can start from a saved artifact instead of calling an LLM, and every stage saves its own artifact.

**Principles that apply across the pipeline**
- Every artifact is a Pydantic v2 model saved as JSON. Each module checks the spec hash before it uses an artifact from an earlier module.
- Untrusted code runs only in the sandbox. Scanners read it from a temp directory, with API keys removed from their environment.
- Evidence comes before verdicts. LLMs propose (threat models, tests, rewrites); only reproducible checks confirm.
- LLM access goes through `backend/llm/client.py` (LiteLLM) with fallback models.

---

## 2. Completed modules

| # | Module | Package | CLI | Tests |
|---|--------|---------|-----|-------|
| 1 | Requirement extraction | `backend/requirements` | `demo.py` | `test_requirements.py` |
| 2 | Multi-LLM generation | `backend/generation` | `demo.py --spec-file` | `test_generation.py` |
| 3 | Oracle | `backend/oracle` | `demo_oracle.py` | `test_oracle.py` |
| 4 | Dynamic test suite | `backend/testing` | `demo_tests.py` | `test_testing.py` |
| 5 | Docker execution engine | `backend/execution`, `sandbox/` | `demo_execution.py`, `demo_pipeline.py` | `test_execution.py` |
| 6 | Adversarial testing | `backend/adversarial` | `demo_adversarial.py` | `test_adversarial.py` |
| 7 | Structural analysis | `backend/quality` | `demo_quality.py`, `demo_evaluation.py` | `test_quality.py` |
| 8 | Verified simplification | `backend/simplification` | `demo_simplification.py` | `test_simplification.py` |
| 9 | Performance & memory | `backend/performance` | `demo_performance.py` | `test_performance.py` |
| 10 | Security verification | `backend/security` | `demo_security.py` | `test_security.py` (17) |
| 11 | Ranking & evidence | `backend/ranking`, `backend/evidence`, `backend/pipeline.py` | `demo_full.py` | `test_ranking.py` (19), `test_evidence.py` (6) |
| 12 | FastAPI integration (first version) | `backend/api`, `run_server.py` | `python run_server.py` | `test_api.py` (6) |
| 13 | React dashboard (first version) | `frontend/` | `npm run build` | screenshot-checked, no automated UI tests yet |

**Git state:** Modules 1–13 are committed on `master` and pushed to `origin/master` at `a3b6be3` (Modules 1–5 in `38c77e0`, 6–9 in `c2025f8`, 10–13 in `295f6ed`). Permanent development rules live in a local, git-ignored `CLAUDE.md`.

### Module 10: Security verification
- **Threat model:** generated once per specification (LLM, or a deterministic fallback with `--no-llm` or when the LLM fails).
  - A property counts as `explicit` only when the specification text it cites really appears in the spec; otherwise it is downgraded to `inferred`.
  - Module 3 oracle properties with category `security` are reused as executable checks.
- **Static analysis:** all findings are *suspected* only.
  - Bandit (mandatory, run with `--ignore-nosec`).
  - AST rules: dangerous operations, plus comparing secret-like values with `==` instead of a constant-time function (CWE-208).
  - Semgrep: optional, local rules in `security_rules/` only.
  - pip-audit: optional. Audits only the candidate's own allowed third-party imports, pinned to locally established versions. Imports outside the allowed list are flagged.
- **Dynamic tests:** the LLM proposes inputs and expected outcomes (a value, or "must raise"). Each expectation is then validated:

  | Expectation status | How it is established |
  |---|---|
  | `independently_validated` | Matches a user-provided example |
  | `corroborated` | The reference agrees |
  | `unresolved` | Neither; never executed as a gate |

  A violation is `confirmed` only for an explicit property with a validated expectation. A violation of an inferred property is only `suspected`. Errors and timeouts are inconclusive.
- **Decision:**
  1. `failed` if there is any confirmed violation.
  2. Otherwise `review_required` if there is a suspected high or critical finding.
  3. Otherwise `inconclusive` if a mandatory scanner is missing or an explicit property is unverified.
  4. Otherwise `passed_scoped_checks`.
- **Regression:** a rewrite and its original are run on identical security tests. Newly failing test IDs are the primary signal; new static-finding signatures are a preliminary one.
- **Dismissals:** an explicit human review can dismiss suspected findings (`--dismiss RULE=reason`). Confirmed findings cannot be dismissed.

### Module 11: Ranking & evidence
- **Aggregator:** builds one `CandidateMetrics` per original and rewrite.
  - An accepted rewrite inherits its parent's Module 6 evidence, including confirmed failures, because Module 8 showed the two are equivalent.
  - Runtime and memory come from one shared representative workload (the largest size of the first workload family).
  - Rejected rewrites are listed, with their reasons.
- **Gates**, applied in order:

  | Gate | Outcome | Trigger |
  |---|---|---|
  | Correctness | `rejected` | Confirmed functional failures, or a rewrite rejected by Module 8 |
  | Correctness | `review_required` | Disagrees with the reference on valid inputs, or output mismatches during profiling |
  | Security | `rejected` | Security `failed` |
  | Security | `review_required` | Security `review_required` |
  | Security | `insufficient_evidence` | Security `inconclusive` or missing |
  | Evidence | `insufficient_evidence` | Fewer than N verified tests (default 10, configurable), incomplete workloads, or missing metrics |

- **Pareto:** noise-aware. Runtime differences within max(5%, 0.01 ms) and memory differences within max(5%, 1 KB) are ties. Cost is O(N²M).
- **Scoring:**
  - Min-max normalization over the eligible set only. If the spread is all noise, every candidate gets 1.0, so there is no division by zero.
  - Weighted score with default weights runtime 35%, memory 20%, SLOC 25%, complexity 20%. Correctness and security are gates, never score dimensions.
  - Pareto-optimal candidates come first, then score, then a stable tie-break.
  - If no candidate passes the gates, no recommendation is made.
- **Recommendation:** generated deterministically, with no LLM. It lists the reasons, the trade-offs (including shorter candidates that were excluded), and improvements over the original.
- **Evidence:**
  - Records concrete failures: functional (Module 6 confirmed and suspected), security (dynamic), and regression (Module 8).
  - Each record includes the input, the minimized input, expected and actual output, where the expectation came from, and whether it was reproduced.
  - No "performance failures" are recorded without a stated budget.
  - Research metrics (Section 32 of the guide) are computed for each evaluation.
- **Reproducibility:** `artifacts/evaluations/<uuid>/` contains the candidate sources, oracle, tests, all reports, counterexamples, `final_report.json`, and a `manifest.json` of sha256 hashes. Environment capture records the sandbox image id, the Python version inside the sandbox, limits, tool versions and models.

### Module 12: FastAPI (`backend/api`)
- **Binding:** `run_server.py` binds to **127.0.0.1:8000** and switches to the project root, because artifact paths are relative.
- **Jobs:** one job runs at a time (the sandbox is the bottleneck). Jobs report progress, keep bounded logs, support cooperative cancellation between stages, and are persisted to `artifacts/jobs/`.
- **Endpoints:**

  | Method | Path | Purpose |
  |---|---|---|
  | GET | `/api/health` | Sandbox, LLM providers, Bandit |
  | GET | `/api/config` | Default weights and presets |
  | GET | `/api/artifacts` | Saved artifacts with spec hashes, for compatible selection |
  | POST | `/api/evaluations` | Start a job |
  | GET | `/api/jobs`, `/api/jobs/{id}` | List jobs, job detail |
  | POST | `/api/jobs/{id}/cancel` | Cancel a job |
  | GET | `/api/evaluations`, `/api/evaluations/{id}` | List evaluations, one evaluation |
  | GET | `/api/evaluations/{id}/reports/{name}` | One module report |
  | POST | `/api/evaluations/{id}/rerank` | Deterministic re-rank from saved evidence (new weights or policy) |

- **Input safety:** artifact ids must be 32-character hex, never paths. Reports are passed through a credential-redaction filter before they are returned.

### Module 13: Dashboard (`frontend/`, React + Vite)
- **Home:** a new-evaluation form, either from saved artifacts (dropdowns filtered to the selected spec's hash) or from a requirement. Toggles control LLM use in M6, M8 and M10. Also lists jobs and past evaluations.
- **Job view:** a live progress bar, the stage list and a log.
- **Evaluation tabs:**

  | Tab | Contents |
  |---|---|
  | Overview | Tiles, recommendation, comparison table with gate reasons, Pareto scatter, runtime bars, noise-floor notice |
  | Ranking | Presets, weight sliders, policy controls; live re-rank |
  | Security | Threat model, per-candidate decisions, scanners, findings, regression |
  | Evidence | Failure explorer with filters and expected-versus-actual detail |
  | Code | Source viewer, side by side for rewrites |
  | Details | Research metrics, environment, warnings, limitations, artifacts |

- **Deep links:** `#/evaluation/<id>/<tab>`. Light and dark themes follow the OS setting. Status chips always pair the color with an icon and a label.

---

## 3. Pending modules

| # | Module | Notes |
|---|--------|-------|
| 13 | Dashboard hardening | Automated UI tests, a richer code diff view, charts per workload family (the current charts use the representative workload only) |
| 14 | Experiments & documentation | Benchmark suite of requirements, random versus adaptive testing at equal budgets, ablations, deployment docs. The research metrics are already in every `final_report.json`. |

---

## 4. Important implementation decisions

1. **Never add fields to `SoftwareSpecification`**: it would change the spec hash and break every saved artifact chain.
2. **Sandbox only, local only.** The API binds to 127.0.0.1. Do not expose it as a public arbitrary-code execution service. Run it only in disposable environments that hold no sensitive data.
3. **Rebuild the image after worker changes** (`docker build -t codeproof-sandbox:1.0 ./sandbox`). `check_available` falls back to `docker images -q`, because Docker Desktop sometimes fails `image inspect <tag>` for an image that exists.
4. **Evidence levels.** Disagreement with the reference alone is *suspected*. *Confirmed* needs a user example, a reviewed property the reference passes, or (in M10) an explicit requirement with a validated expectation.
5. **Rewrites preserve behaviour, including bugs.** Their correctness evidence is inherited from the parent, never washed away.
6. **Holdout tests stay unseen** by the rewriting LLM.
7. **Gates before scores.** No weighted score can compensate for a confirmed correctness or security failure. Without eligible candidates there is no winner.
8. **Noise awareness.** Runtimes below 0.01 ms produce no speedup and no fastest ranking. They are Pareto ties, and the dashboard says so.
9. **One representative workload** for runtime and memory ranking. Every ranked implementation must complete the full workload suite.
10. **The MVP threshold of 10 verified tests** is a policy choice, adjustable in the CLI, API and dashboard.
11. **Scanner hygiene.** Bandit runs with `--ignore-nosec`. Semgrep never downloads rules. pip-audit never installs anything. Scanners run without secrets in their environment.
12. **Re-ranking is pure:** new weights or policy re-use the saved metrics, with no new executions or LLM calls.

---

## 5. File structure and dependencies

```
codeproof/
├── backend/
│   ├── config.py, llm/client.py, pipeline_io.py
│   ├── pipeline.py            # M1–M11 orchestration, PipelineOptions/Context, final report assembly
│   ├── schemas/               # specification, implementation, oracle, test_suite, execution, adversarial,
│   │                          # quality, simplification, performance, security, ranking, evidence
│   ├── requirements/ generation/ oracle/ testing/ execution/ adversarial/ quality/
│   ├── simplification/ performance/
│   ├── security/              # threat_model, prompts, test_generator, bandit_scanner, semgrep_scanner,
│   │                          # dependency_scanner, ast_scanner, scanner_utils, dynamic_tester,
│   │                          # regression_checker, engine
│   ├── ranking/               # aggregator, gates, pareto, normalizer, scorer, recommendation, engine
│   ├── evidence/              # collector (evidence + research metrics), reproducibility, report_generator
│   └── api/                   # app (FastAPI routes + SPA hosting), jobs (background job manager)
├── frontend/                  # React + Vite dashboard (src/App.jsx, components/, styles.css); dist/ is served by FastAPI
├── sandbox/                   # Dockerfile + worker.py (execute / property / profile)
├── tests/                     # pytest; fakes.py = FakeSandbox (real worker in-process) + FakeLLMClient
├── artifacts/                 # git-ignored outputs, including evaluations/<id>/, final_reports/, jobs/
├── demo*.py                   # per-module CLIs; demo_full.py = whole pipeline
└── run_server.py              # API + dashboard on http://127.0.0.1:8000
```

**Python** (`requirements.txt`): pydantic, litellm, python-dotenv, pytest, hypothesis, radon, numpy, ruff, bandit, pip-audit, fastapi, uvicorn[standard], httpx. Semgrep is optional and not installed (it doesn't run natively on Windows).
**Node** (frontend only): react 18, vite 5, @vitejs/plugin-react. You need Node ≥ 18 to rebuild the dashboard.
**External:** Docker Desktop, and API keys in `.env` for at least one provider. These are needed only for LLM stages; saved artifacts with no-LLM toggles need none.

---

## 6. Known bugs and limitations

- **Security:**
  - "Passed scoped checks" is not a guarantee of security.
  - Threat models can be incomplete.
  - Dynamic checks see only return values and exceptions, not side effects or logs.
  - An unexpected exception on a security test is inconclusive (MVP policy).
- **Without an LLM, Module 10 is mostly static:**
  - The deterministic threat model has no generated tests.
  - Explicit security requirements are listed for manual review. They don't block unless `manual_review_blocks` is set.
- **Verified-test counts can be small.** Example: the invoice candidates have 4 verified tests each, so they are held at the default minimum of 10. This is honest but strict; lower the threshold deliberately.
- **Performance:**
  - Only one dimension is scaled.
  - Bounded-integer inputs give too few sizes for a growth fit.
  - Microsecond-scale functions are all ties.
  - Profiling failures are reported as warnings and do not stop the pipeline.
- **Rankings are relative** to the evaluated candidates, and min-max scores are not comparable across evaluations.
- **Jobs:**
  - Cancellation takes effect only between stages.
  - Jobs that were running when the server restarted are marked failed.
  - Engine `print` progress goes to the server console, not the job log; the job log shows stage-level messages.
- **The dashboard has no automated tests.** It was checked by headless-browser screenshots only.
- **Testing gaps:**
  - The LLM paths (M6 targeted inputs, M8 rewrites, M10 threat model and tests) are tested with fake clients only.
  - Real-provider runs still need a manual check.
- `TestSuite` triggers harmless `PytestCollectionWarning`s because of its name.

---

## 7. Next implementation steps

1. **Run one real-LLM evaluation** from a requirement with security relevance (for example the authorization example from the guide). This checks the threat-model and security-test prompts against real providers.
2. **Wire M9 into M8's `performance_verified` check:** no regression against the parent on shared workloads.
3. **Stream engine progress** into job logs; persist cancellation inside long stages.
4. **Module 14:** a benchmark suite of requirements; random versus adaptive testing at equal budgets; ablations (no simplification, no security gate); aggregate the research metrics across evaluations.
5. **Dashboard:** UI tests, per-family performance charts, an editor for human dismissals of findings (an API endpoint that records them).
