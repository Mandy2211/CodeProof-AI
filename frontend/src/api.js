async function request(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) {
    let detail = response.statusText;
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* keep status text */
    }
    throw new Error(detail || `HTTP ${response.status}`);
  }
  return response.json();
}

export const api = {
  health: () => request("/api/health"),
  config: () => request("/api/config"),
  artifacts: () => request("/api/artifacts"),
  jobs: () => request("/api/jobs"),
  job: (id) => request(`/api/jobs/${id}`),
  cancelJob: (id) => request(`/api/jobs/${id}/cancel`, { method: "POST" }),
  startEvaluation: (body) => request("/api/evaluations", { method: "POST", body: JSON.stringify(body) }),
  evaluations: () => request("/api/evaluations"),
  evaluation: (id) => request(`/api/evaluations/${id}`),
  report: (id, name) => request(`/api/evaluations/${id}/reports/${name}`),
  rerank: (id, body) => request(`/api/evaluations/${id}/rerank`, { method: "POST", body: JSON.stringify(body) }),
};
