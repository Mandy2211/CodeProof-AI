import { useEffect, useState } from "react";
import { api } from "./api.js";
import Dashboard from "./components/Dashboard.jsx";
import Home from "./components/Home.jsx";
import JobView from "./components/JobView.jsx";
import { Chip } from "./components/common.jsx";

function useHashRoute() {
  const [hash, setHash] = useState(window.location.hash || "#/");
  useEffect(() => {
    const onChange = () => setHash(window.location.hash || "#/");
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return [hash, (next) => { window.location.hash = next; }];
}

function HealthStatus() {
  const [health, setHealth] = useState(null);
  useEffect(() => { api.health().then(setHealth).catch(() => setHealth({ error: true })); }, []);
  if (!health) return <span>Checking environment…</span>;
  if (health.error) return <Chip status="failed" label="API unreachable" />;
  return (
    <>
      <span title={health.sandbox.message}>
        <Chip status={health.sandbox.ok ? "passed" : "failed"} label={health.sandbox.ok ? "Sandbox ready" : "Sandbox unavailable"} />
      </span>
      <span title="Providers configured in .env">
        <Chip status={health.llm_providers.length ? "passed" : "inconclusive"}
          label={health.llm_providers.length ? `LLM: ${health.llm_providers.join(", ")}` : "No LLM providers"} />
      </span>
      <Chip status={health.bandit ? "passed" : "failed"} label={health.bandit ? `Bandit ${health.bandit}` : "Bandit missing"} />
    </>
  );
}

export default function App() {
  const [hash, navigate] = useHashRoute();
  const [, route, id, tab] = hash.split("/");
  let page = <Home navigate={navigate} />;
  if (route === "job" && id) page = <JobView jobId={id} navigate={navigate} />;
  if (route === "evaluation" && id) page = <Dashboard key={id} evaluationId={id} initialTab={tab} navigate={navigate} />;
  return (
    <>
      <header className="app-header">
        <a className="brand" href="#/">CodeProof AI<span>verification-guided evaluation of LLM-generated code</span></a>
        {route && <a href="#/">← All evaluations</a>}
        <div className="header-status"><HealthStatus /></div>
      </header>
      <main>{page}</main>
    </>
  );
}
