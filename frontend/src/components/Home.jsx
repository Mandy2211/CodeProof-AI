import { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";
import { Chip, ErrorNotice } from "./common.jsx";

function ArtifactSelect({ label, items, value, onChange, describe, optional = true, emptyLabel = "— generate with LLM —" }) {
  return (
    <label className="field">
      <span>{label}</span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{optional ? emptyLabel : "— select —"}</option>
        {items.map((item) => (
          <option key={item.id} value={item.id}>{describe(item)}</option>
        ))}
      </select>
    </label>
  );
}

const short = (id) => id.slice(0, 8);

function NewEvaluation({ onStarted }) {
  const [mode, setMode] = useState("artifacts");
  const [requirement, setRequirement] = useState("");
  const [artifacts, setArtifacts] = useState(null);
  const [selection, setSelection] = useState({ spec_id: "", implementations_id: "", oracle_id: "", suite_id: "", execution_id: "" });
  const [llm, setLlm] = useState({ adversarial: false, simplification: false, security: false });
  const [runPerformance, setRunPerformance] = useState(true);
  const [minVerified, setMinVerified] = useState(10);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { api.artifacts().then(setArtifacts).catch(setError); }, []);

  const spec = artifacts?.specifications.find((s) => s.id === selection.spec_id);
  const compatible = useMemo(() => {
    if (!artifacts || !spec) return { implementations: [], oracles: [], test_suites: [], executions: [] };
    const match = (list) => list.filter((a) => a.spec_hash === spec.spec_hash);
    return {
      implementations: match(artifacts.implementations), oracles: match(artifacts.oracles),
      test_suites: match(artifacts.test_suites), executions: match(artifacts.executions),
    };
  }, [artifacts, spec]);

  const set = (key) => (value) => setSelection((s) => ({ ...s, [key]: value }));
  const chooseSpec = (id) => setSelection({ spec_id: id, implementations_id: "", oracle_id: "", suite_id: "", execution_id: "" });

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const body = {
        use_llm: llm, run_performance: runPerformance,
        ranking: { minimum_verified_tests: Number(minVerified), require_performance: runPerformance },
        ...(mode === "requirement" ? { requirement } : Object.fromEntries(Object.entries(selection).filter(([, v]) => v))),
      };
      const job = await api.startEvaluation(body);
      onStarted(job.job_id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const needsLlm = mode === "requirement" || (spec && (!selection.implementations_id || !selection.oracle_id || !selection.suite_id));
  return (
    <div className="card">
      <h2>New evaluation</h2>
      <p className="card-subtitle">Run Modules 1–11: generate or load candidates, verify them in the sandbox, simplify, profile, check security and rank.</p>
      <div className="tabs">
        <button className={mode === "artifacts" ? "active" : ""} onClick={() => setMode("artifacts")}>From saved artifacts</button>
        <button className={mode === "requirement" ? "active" : ""} onClick={() => setMode("requirement")}>From a requirement</button>
      </div>
      <ErrorNotice error={error} />
      {mode === "requirement" ? (
        <label className="field">
          <span>Software requirement (Modules 1–4 call your configured LLM providers)</span>
          <textarea value={requirement} maxLength={8000} onChange={(e) => setRequirement(e.target.value)}
            placeholder="e.g. Implement a function that determines whether a user may access a document based on role and ownership…" />
        </label>
      ) : !artifacts ? (
        <div className="muted">Loading artifacts…</div>
      ) : (
        <div className="grid-2">
          <ArtifactSelect label="Specification (Module 1)" optional={false} items={artifacts.specifications} value={selection.spec_id}
            onChange={chooseSpec} describe={(s) => `${s.title} · ${s.entry_point} · ${short(s.id)}`} />
          <ArtifactSelect label="Implementations (Module 2)" items={compatible.implementations} value={selection.implementations_id}
            onChange={set("implementations_id")} describe={(a) => `${a.candidates.length} usable · ${a.models.join(", ").slice(0, 60)} · ${short(a.id)}`} />
          <ArtifactSelect label="Oracle (Module 3)" items={compatible.oracles} value={selection.oracle_id}
            onChange={set("oracle_id")} describe={(a) => `${a.status} · ${a.properties} properties · ${short(a.id)}`} />
          <ArtifactSelect label="Test suite (Module 4)" items={compatible.test_suites} value={selection.suite_id}
            onChange={set("suite_id")} describe={(a) => `${a.test_cases} tests · ${short(a.id)}`} />
          <ArtifactSelect label="Execution report (Module 5, optional)" items={compatible.executions} value={selection.execution_id}
            onChange={set("execution_id")} emptyLabel="— run in the sandbox —" describe={(a) => `${a.candidates.join(", ")} · ${a.records} records · ${short(a.id)}`} />
        </div>
      )}
      <div className="field">
        <span>LLM use in later modules (off = deterministic, no API cost)</span>
        <div>
          {["adversarial", "simplification", "security"].map((key) => (
            <label key={key} className="check">
              <input type="checkbox" checked={llm[key]} onChange={(e) => setLlm({ ...llm, [key]: e.target.checked })} />
              {key === "adversarial" ? "M6 targeted inputs" : key === "simplification" ? "M8 LLM rewrite" : "M10 threat model & tests"}
            </label>
          ))}
        </div>
      </div>
      <div className="row">
        <label className="check">
          <input type="checkbox" checked={runPerformance} onChange={(e) => setRunPerformance(e.target.checked)} /> Profile performance (M9)
        </label>
        <label className="check">
          Minimum verified tests
          <input type="number" min={0} style={{ width: 80 }} value={minVerified} onChange={(e) => setMinVerified(e.target.value)} />
        </label>
        <div className="spacer" />
        {needsLlm && <span className="muted small">Missing stages will call your LLM providers.</span>}
        <button className="primary" disabled={busy || (mode === "requirement" ? !requirement.trim() : !selection.spec_id)} onClick={start}>
          {busy ? "Starting…" : "Start evaluation"}
        </button>
      </div>
    </div>
  );
}

export default function Home({ navigate }) {
  const [jobs, setJobs] = useState([]);
  const [evaluations, setEvaluations] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    const load = () => Promise.all([api.jobs(), api.evaluations()])
      .then(([j, e]) => { setJobs(j); setEvaluations(e); })
      .catch(setError);
    load();
    const timer = setInterval(load, 4000);
    return () => clearInterval(timer);
  }, []);

  return (
    <>
      <NewEvaluation onStarted={(id) => navigate(`#/job/${id}`)} />
      <ErrorNotice error={error} />
      <div className="grid-2">
        <div className="card">
          <h2>Jobs</h2>
          {jobs.length === 0 ? <div className="muted">No jobs yet.</div> : (
            <table>
              <thead><tr><th>Job</th><th>Status</th><th>Stage</th></tr></thead>
              <tbody>
                {jobs.slice(0, 12).map((job) => (
                  <tr key={job.job_id} className="clickable" onClick={() => navigate(`#/job/${job.job_id}`)}>
                    <td>{job.title || short(job.job_id)}<div className="muted small">{new Date(job.created_at).toLocaleString()}</div></td>
                    <td><Chip status={job.status} /></td>
                    <td className="small">{job.stage_label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <div className="card">
          <h2>Evaluations</h2>
          {evaluations.length === 0 ? <div className="muted">No completed evaluations yet.</div> : (
            <table>
              <thead><tr><th>Specification</th><th className="num">Impl.</th><th className="num">Eligible</th><th>Recommended</th></tr></thead>
              <tbody>
                {evaluations.map((e) => (
                  <tr key={e.evaluation_id} className="clickable" onClick={() => navigate(`#/evaluation/${e.evaluation_id}`)}>
                    <td>{e.title}<div className="muted small">{e.entry_point} · {new Date(e.created_at).toLocaleString()}</div></td>
                    <td className="num">{e.summary.implementations}</td>
                    <td className="num">{e.summary.eligible}</td>
                    <td>{e.recommended ?? <span className="muted">none</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </>
  );
}
