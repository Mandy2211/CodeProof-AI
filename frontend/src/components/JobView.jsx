import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { Chip, ErrorNotice, Loading } from "./common.jsx";

const FINAL = ["completed", "failed", "cancelled"];

export default function JobView({ jobId, navigate }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);
  const logRef = useRef(null);

  useEffect(() => {
    let timer;
    const poll = async () => {
      try {
        const data = await api.job(jobId);
        setJob(data);
        if (!FINAL.includes(data.status)) timer = setTimeout(poll, 1500);
      } catch (e) {
        setError(e);
      }
    };
    poll();
    return () => clearTimeout(timer);
  }, [jobId]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [job?.logs?.length]);

  if (error) return <ErrorNotice error={error} />;
  if (!job) return <Loading />;
  const currentIndex = job.stages.findIndex((s) => s.key === job.stage);
  return (
    <div className="card">
      <div className="row">
        <h2 style={{ margin: 0 }}>{job.title || "Evaluation job"}</h2>
        <Chip status={job.status} />
        <div className="spacer" />
        {!FINAL.includes(job.status) && <button onClick={() => api.cancelJob(jobId)}>Cancel</button>}
        {job.evaluation_id && (
          <button className="primary" onClick={() => navigate(`#/evaluation/${job.evaluation_id}`)}>Open results</button>
        )}
      </div>
      <p className="card-subtitle" style={{ marginTop: 8 }}>{job.stage_label} · {Math.round(job.progress * 100)}%</p>
      <div className="progress"><div style={{ width: `${Math.round(job.progress * 100)}%` }} /></div>
      <div className="stages">
        {job.stages.map((stage, i) => (
          <span key={stage.key}
            className={`stage ${job.status === "completed" || i < currentIndex ? "done" : i === currentIndex && job.status === "running" ? "current" : ""}`}>
            {job.status === "completed" || i < currentIndex ? "✓ " : ""}{stage.label}
          </span>
        ))}
      </div>
      {job.error && <div className="notice error">{job.error}</div>}
      <h3>Log</h3>
      <pre className="logs mono" ref={logRef}>{(job.logs || []).join("\n") || "Waiting for the worker…"}</pre>
    </div>
  );
}
