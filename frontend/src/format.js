export const METRIC_LABELS = {
  median_runtime_ms: "Runtime",
  peak_memory_kb: "Memory",
  sloc: "Source lines",
  cyclomatic_complexity: "Complexity",
};

export function fmt(value, digits = 3) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") {
    if (Number.isInteger(value)) return value.toLocaleString();
    return value.toFixed(digits);
  }
  return String(value);
}

export function fmtMs(value) {
  if (value === null || value === undefined) return "—";
  if (value < 1) return `${value.toFixed(3)} ms`;
  if (value < 100) return `${value.toFixed(2)} ms`;
  return `${Math.round(value).toLocaleString()} ms`;
}

export function fmtKb(value) {
  if (value === null || value === undefined) return "—";
  if (value >= 1024) return `${(value / 1024).toFixed(1)} MB`;
  return `${value.toFixed(1)} KB`;
}

export function json(value) {
  if (value === undefined) return "—";
  return JSON.stringify(value, null, 2);
}

// Status chips: color never carries meaning alone (icon + label).
const DECISIONS = {
  eligible: ["good", "✓", "Eligible"],
  rejected: ["critical", "✕", "Rejected"],
  review_required: ["warning", "!", "Review"],
  insufficient_evidence: ["neutral", "?", "Insufficient evidence"],
  passed_scoped_checks: ["good", "✓", "Passed scoped checks"],
  failed: ["critical", "✕", "Failed"],
  inconclusive: ["neutral", "?", "Inconclusive"],
  missing: ["neutral", "–", "Not evaluated"],
  provisionally_accepted: ["good", "✓", "Accepted"],
  confirmed: ["critical", "✕", "Confirmed"],
  suspected: ["warning", "!", "Suspected"],
  dismissed: ["neutral", "–", "Dismissed"],
  completed: ["good", "✓", "Completed"],
  running: ["neutral", "…", "Running"],
  queued: ["neutral", "…", "Queued"],
  cancelled: ["neutral", "–", "Cancelled"],
  passed: ["good", "✓", "Passed"],
  unvalidated: ["neutral", "?", "Unvalidated"],
  critical: ["critical", "!", "Critical"],
  high: ["serious", "!", "High"],
  medium: ["warning", "!", "Medium"],
  low: ["neutral", "·", "Low"],
};

export function statusInfo(status) {
  return DECISIONS[status] || ["neutral", "·", String(status ?? "—").replaceAll("_", " ")];
}
