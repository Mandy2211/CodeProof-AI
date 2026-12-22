import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api.js";
import { NoiseNote, ParetoChart, RuntimeBars } from "./charts.jsx";
import { Chip, ErrorNotice, Loading } from "./common.jsx";
import { fmt, fmtKb, fmtMs, json, METRIC_LABELS } from "../format.js";

const TABS = ["Overview", "Ranking", "Security", "Evidence", "Code", "Details"];

function Tiles({ summary }) {
  const tiles = [
    ["Implementations", summary.implementations],
    ["Eligible", summary.eligible],
    ["Rejected", summary.rejected],
    ["Held for review/evidence", summary.held],
    ["Test inputs", summary.test_inputs],
    ["Security violations", summary.security_violations],
  ];
  return (
    <div className="tiles">
      {tiles.map(([label, value]) => (
        <div className="tile" key={label}><div className="label">{label}</div><div className="value">{value ?? "—"}</div></div>
      ))}
    </div>
  );
}

function RecommendationCard({ ranking }) {
  const rec = ranking.recommendation;
  if (!rec) return null;
  const none = !rec.candidate_id;
  const improvements = Object.entries(rec.improvements || {}).filter(([, v]) => v !== null && v !== undefined);
  return (
    <div className={`card recommendation ${none ? "none" : ""}`}>
      <div className="muted small">{none ? "No recommendation" : "Recommended implementation"}</div>
      <div className="headline">{rec.headline}</div>
      {improvements.length > 0 && (
        <div className="row" style={{ marginBottom: 8 }}>
          {improvements.map(([key, value]) => (
            <div className="tile" key={key} style={{ minWidth: 150 }}>
              <div className="label">{key.replaceAll("_", " ").replace(" pct", "")}</div>
              <div className="value">{key.includes("speedup") ? `${value.toFixed(2)}×` : `${value.toFixed(1)}%`}</div>
            </div>
          ))}
        </div>
      )}
      <ul className="tight">{rec.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
      {rec.trade_offs.length > 0 && (
        <>
          <h4 style={{ marginTop: 10 }}>Trade-offs</h4>
          <ul className="tight">{rec.trade_offs.map((t) => <li key={t}>{t}</li>)}</ul>
        </>
      )}
      <div className="muted small" style={{ marginTop: 8 }}>{rec.caveats.join(" ")}</div>
    </div>
  );
}

function ComparisonTable({ ranking, onSelect, selected }) {
  const rows = Object.values(ranking.candidates);
  return (
    <div style={{ overflowX: "auto" }}>
      <table>
        <thead>
          <tr>
            <th>Candidate</th><th>Type</th><th className="num">Verified</th><th className="num">Confirmed failures</th>
            <th className="num">SLOC</th><th className="num">Max CC</th><th className="num">Runtime</th><th className="num">Memory</th>
            <th>Security</th><th>Eligibility</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((c) => {
            const decision = ranking.decisions[c.candidate_id];
            return (
              <tr key={c.candidate_id} className={`clickable ${selected === c.candidate_id ? "selected" : ""}`}
                onClick={() => onSelect?.(c.candidate_id)}>
                <td><strong>{c.candidate_id}</strong><div className="muted small">{c.model_name}</div></td>
                <td className="small">{c.candidate_type}{c.parent_candidate_id ? ` of ${c.parent_candidate_id}` : ""}</td>
                <td className="num">{c.passed_verified_tests}/{c.verified_tests}</td>
                <td className="num">{c.confirmed_functional_failures}</td>
                <td className="num">{fmt(c.sloc)}</td>
                <td className="num">{fmt(c.cyclomatic_complexity)}</td>
                <td className="num">{fmtMs(c.median_runtime_ms)}</td>
                <td className="num">{fmtKb(c.peak_memory_kb)}</td>
                <td><Chip status={c.security_status} /></td>
                <td><Chip status={decision.status} />
                  {[...decision.rejected, ...decision.review, ...decision.insufficient].map((r) => (
                    <div key={r} className="muted small">{r}</div>
                  ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function Overview({ report, ranking }) {
  const [selected, setSelected] = useState(null);
  return (
    <>
      <Tiles summary={{ ...report.summary, eligible: ranking.eligible.length }} />
      <RecommendationCard ranking={ranking} />
      <div className="card">
        <h3>Candidate comparison</h3>
        <p className="card-subtitle">Gates run before any scoring: a candidate cannot buy back a confirmed failure with speed or brevity.</p>
        <ComparisonTable ranking={ranking} onSelect={setSelected} selected={selected} />
      </div>
      <div className="grid-2">
        <div className="card">
          <h3>Pareto frontier</h3>
          <p className="card-subtitle">Runtime versus code length. Lower-left is better on both; differences below the timer noise floor count as ties.</p>
          <ParetoChart candidates={ranking.candidates} decisions={ranking.decisions} ranking={ranking} />
        </div>
        <div className="card">
          <h3>Runtime comparison</h3>
          <p className="card-subtitle">Median runtime on one shared representative workload ({Object.values(ranking.candidates)[0]?.representative_workload ?? "n/a"}).</p>
          <NoiseNote candidates={ranking.candidates} />
          <RuntimeBars candidates={ranking.candidates} decisions={ranking.decisions} />
        </div>
      </div>
    </>
  );
}

function RankingTab({ evaluationId, presets, ranking, setRanking }) {
  const [weights, setWeights] = useState(ranking.config.weights);
  const [policy, setPolicy] = useState({
    minimum_verified_tests: ranking.config.minimum_verified_tests,
    require_performance: ranking.config.require_performance,
    require_security: ranking.config.require_security,
    hold_suspected_failures: ranking.config.hold_suspected_failures,
  });
  const [error, setError] = useState(null);
  const first = useRef(true);

  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const timer = setTimeout(() => {
      api.rerank(evaluationId, { weights, ...policy, minimum_verified_tests: Number(policy.minimum_verified_tests) })
        .then((r) => { setRanking(r); setError(null); })
        .catch(setError);
    }, 250);
    return () => clearTimeout(timer);
  }, [weights, policy]);

  const total = Object.values(weights).reduce((a, b) => a + Number(b), 0) || 1;
  return (
    <div className="grid-3">
      <div className="card">
        <h3>Ranking</h3>
        <p className="card-subtitle">Pareto-optimal candidates first, then by preference score. Scores are relative to this candidate set.</p>
        <ErrorNotice error={error} />
        {ranking.ranked.length === 0 ? (
          <div className="notice">No candidate passed the eligibility gates under this policy, so nothing is ranked.</div>
        ) : (
          <table>
            <thead><tr><th className="num">#</th><th>Candidate</th><th className="num">Score</th><th>Pareto</th>
              {ranking.objectives.map((o) => <th key={o} className="num">{METRIC_LABELS[o]}</th>)}</tr></thead>
            <tbody>
              {ranking.ranked.map((row) => (
                <tr key={row.candidate_id} className={row.candidate_id === ranking.recommended_candidate_id ? "selected" : ""}>
                  <td className="num">{row.rank}</td>
                  <td><strong>{row.candidate_id}</strong>{row.candidate_id === ranking.recommended_candidate_id && <span className="muted small"> · recommended</span>}</td>
                  <td className="num">{row.score.toFixed(1)}</td>
                  <td className="small">{row.pareto_optimal ? "✓ optimal" : `dominated by ${row.dominated_by.join(", ")}`}</td>
                  {ranking.objectives.map((o) => <td key={o} className="num">{(row.normalized[o] * 100).toFixed(0)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <h4 style={{ marginTop: 14 }}>Excluded before ranking</h4>
        <ul className="tight">
          {Object.values(ranking.decisions).filter((d) => d.status !== "eligible").map((d) => (
            <li key={d.candidate_id}><strong>{d.candidate_id}</strong> <Chip status={d.status} /> {[...d.rejected, ...d.review, ...d.insufficient].join("; ")}</li>
          ))}
          {Object.values(ranking.decisions).every((d) => d.status === "eligible") && <li className="muted">None</li>}
        </ul>
        {ranking.notes.map((n) => <div key={n} className="muted small">{n}</div>)}
      </div>
      <div className="card">
        <h3>Preferences</h3>
        <div className="row" style={{ marginBottom: 8 }}>
          {Object.entries(presets).map(([name, preset]) => (
            <button key={name} onClick={() => setWeights(preset)}>{name[0].toUpperCase() + name.slice(1)}</button>
          ))}
        </div>
        {Object.keys(weights).map((key) => (
          <div className="slider-row" key={key}>
            <span>{METRIC_LABELS[key]}</span>
            <input type="range" min="0" max="1" step="0.05" value={weights[key]}
              disabled={!policy.require_performance && (key === "median_runtime_ms" || key === "peak_memory_kb")}
              onChange={(e) => setWeights({ ...weights, [key]: Number(e.target.value) })} />
            <span className="num">{Math.round((weights[key] / total) * 100)}%</span>
          </div>
        ))}
        <h3 style={{ marginTop: 16 }}>Verification policy</h3>
        <label className="field">
          <span>Minimum independently verified tests</span>
          <input type="number" min={0} value={policy.minimum_verified_tests}
            onChange={(e) => setPolicy({ ...policy, minimum_verified_tests: e.target.value })} />
        </label>
        {[["require_performance", "Require complete performance evidence"], ["require_security", "Require completed security checks"],
          ["hold_suspected_failures", "Hold candidates that disagree with the reference"]].map(([key, label]) => (
          <div key={key}><label className="check">
            <input type="checkbox" checked={policy[key]} onChange={(e) => setPolicy({ ...policy, [key]: e.target.checked })} />{label}
          </label></div>
        ))}
        <p className="muted small">Re-ranking reuses the saved evidence: it is deterministic and makes no new executions or LLM calls.</p>
      </div>
    </div>
  );
}

function SecurityTab({ evaluationId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => { api.report(evaluationId, "security").then(setData).catch(setError); }, [evaluationId]);
  if (error) return <ErrorNotice error={error} />;
  if (!data) return <Loading />;
  const model = data.threat_model;
  const counts = data.security_tests.tests.reduce((acc, t) => ({ ...acc, [t.expectation_status]: (acc[t.expectation_status] || 0) + 1 }), {});
  return (
    <>
      <div className="card">
        <h3>Threat model</h3>
        <p className="card-subtitle">
          Generated once for the specification ({model.source}{model.generation_model ? `, ${model.generation_model}` : ""}); every implementation is checked against the same properties.
          The LLM proposes properties but is never the authority: only reproducible tests confirm violations.
        </p>
        <table>
          <thead><tr><th>ID</th><th>Property</th><th>Origin</th><th>Method</th><th>Severity</th></tr></thead>
          <tbody>
            {model.security_properties.map((p) => (
              <tr key={p.property_id}><td className="mono">{p.property_id}</td><td>{p.description}</td>
                <td className="small">{p.origin.replace("_requirement", "")}</td><td className="small">{p.verification_method.replace("_", " ")}</td>
                <td><Chip status={p.severity} /></td></tr>
            ))}
          </tbody>
        </table>
        {model.warnings.map((w) => <div key={w} className="muted small">⚠ {w}</div>)}
        <p className="muted small" style={{ marginTop: 8 }}>
          Security tests: {data.security_tests.tests.length} ({counts.independently_validated || 0} independently validated,
          {" "}{counts.corroborated || 0} corroborated, {counts.unresolved || 0} unresolved — unresolved tests can never confirm a violation).
        </p>
      </div>
      {Object.values(data.reports).map((report) => {
        const active = report.findings.filter((f) => f.status !== "dismissed");
        return (
          <div className="card" key={report.candidate_id}>
            <div className="row">
              <h3 style={{ margin: 0 }}>{report.candidate_id}</h3>
              <Chip status={report.decision} />
              {report.kind === "rewrite" && <span className="muted small">rewrite of {report.parent_candidate_id}</span>}
              <div className="spacer" />
              <span className="muted small">tests passed {report.tests_passed} · failed {report.tests_failed} · inconclusive {report.tests_inconclusive} · unvalidated {report.tests_unvalidated}</span>
            </div>
            <div className="row small muted" style={{ margin: "8px 0" }}>
              {report.scanners.map((s) => <span key={s.scanner}>{s.scanner}: {s.status}{s.version ? ` (${s.version})` : ""}</span>)}
            </div>
            {report.reasons.length > 0 && <ul className="tight">{report.reasons.map((r) => <li key={r}>{r}</li>)}</ul>}
            {report.regression && (report.regression.regressed || report.regression.fixed_tests.length > 0) && (
              <div className="notice small">Versus original: newly failing {report.regression.newly_failing_tests.join(", ") || "none"}; fixed {report.regression.fixed_tests.join(", ") || "none"}; new static findings {report.regression.new_static_signatures.join(", ") || "none"}</div>
            )}
            {active.length > 0 ? (
              <table>
                <thead><tr><th>Status</th><th>Severity</th><th>Rule</th><th>Source</th><th>Finding</th></tr></thead>
                <tbody>
                  {active.map((f) => (
                    <tr key={f.finding_id}><td><Chip status={f.status} /></td><td><Chip status={f.severity} /></td>
                      <td className="mono">{f.rule_id}</td><td className="small">{f.source}{f.line_number ? ` · line ${f.line_number}` : ""}</td>
                      <td>{f.description}</td></tr>
                  ))}
                </tbody>
              </table>
            ) : <div className="muted small">No findings.</div>}
            {report.manual_review_properties.length > 0 && <div className="muted small">Manual review: {report.manual_review_properties.join("; ")}</div>}
          </div>
        );
      })}
      <div className="card muted small">{data.limitations.map((l) => <div key={l}>• {l}</div>)}</div>
    </>
  );
}

function EvidenceTab({ report }) {
  const [filter, setFilter] = useState({ type: "", confidence: "", candidate: "" });
  const items = report.evidence.filter((e) =>
    (!filter.type || e.failure_type === filter.type) && (!filter.confidence || e.confidence === filter.confidence) &&
    (!filter.candidate || e.candidate_id === filter.candidate));
  const [selectedId, setSelectedId] = useState(null);
  const selected = items.find((e) => e.evidence_id === selectedId) || items[0];
  const options = (key) => [...new Set(report.evidence.map((e) => e[key]))];
  if (report.evidence.length === 0) {
    return <div className="card"><h3>Failure evidence</h3><div className="muted">No confirmed or suspected failures were recorded for this evaluation.</div></div>;
  }
  return (
    <div className="grid-2">
      <div className="card">
        <h3>Failure evidence</h3>
        <div className="row" style={{ marginBottom: 10 }}>
          <select value={filter.type} onChange={(e) => setFilter({ ...filter, type: e.target.value })}>
            <option value="">All types</option>{options("failure_type").map((o) => <option key={o}>{o}</option>)}
          </select>
          <select value={filter.confidence} onChange={(e) => setFilter({ ...filter, confidence: e.target.value })}>
            <option value="">All confidence</option>{options("confidence").map((o) => <option key={o}>{o}</option>)}
          </select>
          <select value={filter.candidate} onChange={(e) => setFilter({ ...filter, candidate: e.target.value })}>
            <option value="">All candidates</option>{options("candidate_id").map((o) => <option key={o}>{o}</option>)}
          </select>
        </div>
        <div className="scroll">
          {items.map((e) => (
            <div key={e.evidence_id} className={`evidence-item ${selected?.evidence_id === e.evidence_id ? "selected" : ""}`}
              onClick={() => setSelectedId(e.evidence_id)}>
              <div className="row"><strong>{e.candidate_id}</strong><Chip status={e.confidence} /><span className="muted small">{e.failure_type}</span></div>
              <div className="small muted">{e.discovery_method}{e.requirement_id ? ` · ${e.requirement_id}` : ""}</div>
            </div>
          ))}
        </div>
      </div>
      {selected && (
        <div className="card">
          <div className="row"><h3 style={{ margin: 0 }}>Counterexample {selected.evidence_id}</h3><Chip status={selected.confidence} />
            {selected.severity && <Chip status={selected.severity} />}</div>
          <p className="card-subtitle" style={{ marginTop: 6 }}>{selected.candidate_id} · {selected.failure_type}</p>
          {(selected.requirement || selected.description) && (
            <><h4>Violated requirement / observation</h4><p>{selected.requirement || selected.description}</p></>
          )}
          <h4>{selected.minimized_input ? "Minimized failing input" : "Failing input"}</h4>
          <pre className="code">{json(selected.minimized_input || selected.original_input)}</pre>
          {selected.minimized_input && <details><summary className="small muted">Original input</summary><pre className="code">{json(selected.original_input)}</pre></details>}
          <div className="grid-2" style={{ marginTop: 10 }}>
            <div><h4>Expected</h4><pre className="code">{json(selected.expected_output)}</pre></div>
            <div><h4>Actual</h4><pre className="code">{json(selected.actual_output)}</pre></div>
          </div>
          <div className="kv" style={{ marginTop: 10 }}>
            <div>Discovery</div><div>{selected.discovery_method}</div>
            <div>Expectation from</div><div>{selected.oracle_origin}</div>
            <div>Reproduced</div><div>{selected.reproduced === null || selected.reproduced === undefined ? "not re-run" : selected.reproduced ? "yes" : "no"}</div>
            <div>Source hash</div><div className="mono small">{selected.source_code_hash.slice(0, 16)}…</div>
          </div>
        </div>
      )}
    </div>
  );
}

function CodeTab({ report }) {
  const ids = Object.keys(report.candidates);
  const [selected, setSelected] = useState(ids[0]);
  const candidate = report.candidates[selected];
  const parent = candidate?.parent ? report.candidates[candidate.parent] : null;
  return (
    <div className="card">
      <div className="row" style={{ marginBottom: 12 }}>
        <h3 style={{ margin: 0 }}>Source code</h3>
        <select value={selected} onChange={(e) => setSelected(e.target.value)}>
          {ids.map((id) => <option key={id} value={id}>{id} ({report.candidates[id].type})</option>)}
        </select>
        <span className="muted small">{candidate?.model}</span>
      </div>
      {parent ? (
        <div className="grid-2">
          <div><h4>Original · {candidate.parent}</h4><pre className="code">{parent.source_code}</pre></div>
          <div><h4>Rewrite · {selected}</h4><pre className="code">{candidate.source_code}</pre></div>
        </div>
      ) : <pre className="code">{candidate?.source_code}</pre>}
      <p className="muted small" style={{ marginTop: 8 }}>sha256 {candidate?.source_hash}</p>
    </div>
  );
}

function DetailsTab({ report }) {
  const metrics = report.research_metrics;
  const env = report.environment || {};
  return (
    <div className="grid-2">
      <div className="card">
        <h3>Research metrics</h3>
        <p className="card-subtitle">Module 14 experiment metrics; "—" means this evaluation produced no data for it.</p>
        <div className="kv">
          {Object.entries(metrics).map(([k, v]) => (<Fragment key={k}><div>{k.replaceAll("_", " ")}</div><div>{fmt(v)}</div></Fragment>))}
        </div>
      </div>
      <div className="card">
        <h3>Environment</h3>
        <div className="kv small">
          <div>Host Python</div><div>{env.python_version}</div>
          <div>Sandbox image</div><div className="mono">{env.sandbox_image} {env.sandbox_image_id?.slice(7, 19)}</div>
          <div>Sandbox Python</div><div>{env.sandbox_python ?? "—"}</div>
          <div>Limits</div><div className="mono">{env.execution_limits ? Object.entries(env.execution_limits).map(([k, v]) => `${k}=${v}`).join(" ") : "—"}</div>
          <div>Models</div><div>{Object.entries(env.models || {}).filter(([, v]) => v).map(([k, v]) => `${k}: ${v}`).join(", ") || "—"}</div>
          <div>Tools</div><div>{Object.entries(env.tool_versions || {}).map(([k, v]) => `${k} ${v ?? "n/a"}`).join(", ")}</div>
        </div>
      </div>
      <div className="card">
        <h3>Warnings</h3>
        {(report.summary.warnings || []).length ? <ul className="tight">{report.summary.warnings.map((w) => <li key={w}>{w}</li>)}</ul> : <div className="muted">None</div>}
        <h3 style={{ marginTop: 12 }}>Limitations</h3>
        <ul className="tight small">{report.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
      </div>
      <div className="card">
        <h3>Artifacts</h3>
        <div className="kv small">
          {Object.entries(report.summary.artifact_paths || {}).map(([k, v]) => (<Fragment key={k}><div>{k}</div><div className="mono">{v}</div></Fragment>))}
        </div>
        <p className="muted small">Full evaluation folder: artifacts/evaluations/{report.evaluation_id}/</p>
      </div>
    </div>
  );
}

export default function Dashboard({ evaluationId, initialTab, navigate }) {
  const [report, setReport] = useState(null);
  const [ranking, setRanking] = useState(null);
  const [presets, setPresets] = useState({});
  const tab = TABS.find((t) => t.toLowerCase() === (initialTab || "").toLowerCase()) || "Overview";
  const setTab = (t) => navigate(`#/evaluation/${evaluationId}/${t.toLowerCase()}`);
  const [error, setError] = useState(null);

  useEffect(() => {
    Promise.all([api.evaluation(evaluationId), api.config()])
      .then(([r, c]) => { setReport(r); setRanking(r.ranking); setPresets(c.presets); })
      .catch(setError);
  }, [evaluationId]);

  const title = useMemo(() => report?.specification?.title, [report]);
  if (error) return <ErrorNotice error={error} />;
  if (!report || !ranking) return <Loading />;
  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h2 style={{ margin: 0 }}>{title}</h2>
        <span className="muted mono small">{report.specification.entry_point}()</span>
        <div className="spacer" />
        <span className="muted small">{new Date(report.created_at).toLocaleString()} · {report.evaluation_id.slice(0, 8)}</span>
      </div>
      <div className="tabs">
        {TABS.map((t) => <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>{t}{t === "Evidence" ? ` (${report.evidence.length})` : ""}</button>)}
      </div>
      {tab === "Overview" && <Overview report={report} ranking={ranking} />}
      {tab === "Ranking" && <RankingTab evaluationId={evaluationId} presets={presets} ranking={ranking} setRanking={setRanking} />}
      {tab === "Security" && <SecurityTab evaluationId={evaluationId} />}
      {tab === "Evidence" && <EvidenceTab report={report} />}
      {tab === "Code" && <CodeTab report={report} />}
      {tab === "Details" && <DetailsTab report={report} />}
    </>
  );
}
