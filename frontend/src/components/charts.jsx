import { useTooltip } from "./common.jsx";
import { fmtKb, fmtMs } from "../format.js";

function niceTicks(min, max, count = 5) {
  if (min === max) {
    const pad = Math.abs(min) * 0.1 || 1;
    min -= pad;
    max += pad;
  }
  const span = max - min;
  const step0 = span / count;
  const magnitude = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => span / s <= count) || magnitude * 10;
  const start = Math.floor(min / step) * step;
  const ticks = [];
  for (let v = start; v <= max + step * 1e-9; v += step) ticks.push(Number(v.toPrecision(12)));
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

/**
 * Pareto scatter: runtime (x) vs SLOC (y). Lower-left is better on both.
 * Identity uses at most one series hue: frontier = series blue, dominated eligible = gray,
 * excluded = faded gray cross. Every point is direct-labeled; the comparison table is the table view.
 */
const NOISE_FLOOR_MS = 0.01;

export function NoiseNote({ candidates }) {
  const values = Object.values(candidates).map((c) => c.median_runtime_ms).filter((v) => v != null);
  if (!values.length || Math.max(...values) >= NOISE_FLOOR_MS) return null;
  return (
    <div className="notice small">
      All runtimes are below the {NOISE_FLOOR_MS} ms timer resolution: the differences are noise and are treated as ties when ranking.
    </div>
  );
}

export function ParetoChart({ candidates, decisions, ranking }) {
  const tip = useTooltip();
  const ranked = Object.fromEntries((ranking.ranked || []).map((r) => [r.candidate_id, r]));
  const points = Object.values(candidates).filter((c) => c.median_runtime_ms != null && c.sloc != null);
  if (points.length === 0) {
    return <div className="muted">No candidate has both a runtime measurement and SLOC; nothing to plot.</div>;
  }
  const W = 560, H = 320, m = { l: 52, r: 24, t: 12, b: 44 };
  const xs = points.map((p) => p.median_runtime_ms);
  const ys = points.map((p) => p.sloc);
  const xt = niceTicks(0, Math.max(...xs));
  const yt = niceTicks(0, Math.max(...ys));
  const x = (v) => m.l + ((v - xt[0]) / (xt[xt.length - 1] - xt[0])) * (W - m.l - m.r);
  const y = (v) => H - m.b - ((v - yt[0]) / (yt[yt.length - 1] - yt[0])) * (H - m.t - m.b);
  const kind = (c) => {
    if (decisions[c.candidate_id]?.status !== "eligible") return "excluded";
    return ranked[c.candidate_id]?.pareto_optimal ? "frontier" : "dominated";
  };
  const frontier = points.filter((p) => kind(p) === "frontier").sort((a, b) => a.median_runtime_ms - b.median_runtime_ms);

  return (
    <div className="chart">
      <div className="legend">
        <span><span className="swatch" style={{ background: "var(--series-1)" }} />Pareto-optimal (eligible)</span>
        <span><span className="swatch" style={{ background: "var(--muted-mark)" }} />Dominated (eligible)</span>
        <span>✕ Excluded by a gate</span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Runtime versus source lines for each candidate">
        {yt.map((t) => (
          <g key={`y${t}`}>
            <line className="gridline" x1={m.l} x2={W - m.r} y1={y(t)} y2={y(t)} />
            <text x={m.l - 8} y={y(t) + 4} textAnchor="end">{t}</text>
          </g>
        ))}
        {xt.map((t) => (
          <text key={`x${t}`} x={x(t)} y={H - m.b + 18} textAnchor="middle">{t}</text>
        ))}
        <line className="axis" x1={m.l} x2={W - m.r} y1={H - m.b} y2={H - m.b} />
        <text x={(m.l + W - m.r) / 2} y={H - 6} textAnchor="middle">Median runtime (ms) on the representative workload</text>
        <text x={14} y={(m.t + H - m.b) / 2} textAnchor="middle" transform={`rotate(-90 14 ${(m.t + H - m.b) / 2})`}>
          Source lines (SLOC)
        </text>
        {frontier.length > 1 && (
          <polyline
            fill="none" stroke="var(--series-1)" strokeWidth="2" strokeDasharray="6 4" opacity="0.6"
            points={frontier.map((p) => `${x(p.median_runtime_ms)},${y(p.sloc)}`).join(" ")}
          />
        )}
        {points.map((p) => {
          const k = kind(p);
          const cx = x(p.median_runtime_ms), cy = y(p.sloc);
          const content = (
            <>
              <div className="t-title">{p.candidate_id}</div>
              <div>{p.model_name}</div>
              <div>Runtime {fmtMs(p.median_runtime_ms)} · Memory {fmtKb(p.peak_memory_kb)}</div>
              <div>SLOC {p.sloc} · Max CC {p.cyclomatic_complexity ?? "—"}</div>
              <div>{k === "frontier" ? "Pareto-optimal" : k === "dominated" ? `Dominated by ${ranked[p.candidate_id]?.dominated_by?.join(", ")}` : `Excluded: ${decisions[p.candidate_id]?.status?.replaceAll("_", " ")}`}</div>
            </>
          );
          return (
            <g key={p.candidate_id} onMouseMove={(e) => tip.show(e, content)} onMouseLeave={tip.hide}>
              <circle cx={cx} cy={cy} r={14} fill="transparent" />
              {k === "excluded" ? (
                <path d={`M${cx - 5},${cy - 5}L${cx + 5},${cy + 5}M${cx + 5},${cy - 5}L${cx - 5},${cy + 5}`}
                  stroke="var(--muted-mark)" strokeWidth="2" />
              ) : (
                <circle cx={cx} cy={cy} r={5.5} fill={k === "frontier" ? "var(--series-1)" : "var(--muted-mark)"}
                  stroke="var(--surface-1)" strokeWidth="2" />
              )}
              <text x={cx > W - m.r - 90 ? cx - 9 : cx + 9} y={cy - 8} textAnchor={cx > W - m.r - 90 ? "end" : "start"}
                className={k === "excluded" ? "" : "label-primary"}>{p.candidate_id}</text>
            </g>
          );
        })}
      </svg>
      {tip.node}
    </div>
  );
}

/** Horizontal bars, one series (one color); excluded candidates are faded and labeled. */
export function RuntimeBars({ candidates, decisions }) {
  const tip = useTooltip();
  const rows = Object.values(candidates)
    .filter((c) => c.median_runtime_ms != null)
    .sort((a, b) => a.median_runtime_ms - b.median_runtime_ms);
  if (rows.length === 0) return <div className="muted">No runtime measurements.</div>;
  const W = 560, rowH = 30, m = { l: 120, r: 90, t: 6, b: 26 };
  const H = m.t + m.b + rows.length * rowH;
  const ticks = niceTicks(0, Math.max(...rows.map((r) => r.median_runtime_ms)), 4);
  const max = ticks[ticks.length - 1];
  const x = (v) => m.l + (v / max) * (W - m.l - m.r);
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Median runtime per candidate">
        {ticks.map((t) => (
          <g key={t}>
            <line className="gridline" x1={x(t)} x2={x(t)} y1={m.t} y2={H - m.b} />
            <text x={x(t)} y={H - 8} textAnchor="middle">{t}</text>
          </g>
        ))}
        {rows.map((r, i) => {
          const excluded = decisions[r.candidate_id]?.status !== "eligible";
          const top = m.t + i * rowH + 6, h = rowH - 12, w = Math.max(2, x(r.median_runtime_ms) - m.l);
          return (
            <g key={r.candidate_id}
              onMouseMove={(e) => tip.show(e, (<><div className="t-title">{r.candidate_id}</div><div>{fmtMs(r.median_runtime_ms)} median</div><div>{r.representative_workload}</div>{excluded && <div>Excluded: {decisions[r.candidate_id]?.status?.replaceAll("_", " ")}</div>}</>))}
              onMouseLeave={tip.hide}>
              <rect x={m.l} y={top - 4} width={W - m.l} height={h + 8} fill="transparent" />
              <text x={m.l - 8} y={top + h / 2 + 4} textAnchor="end" className="label-primary">{r.candidate_id}</text>
              <path
                d={`M${m.l},${top} H${m.l + w - 4} a4,4 0 0 1 4,4 V${top + h - 4} a4,4 0 0 1 -4,4 H${m.l} Z`}
                fill={excluded ? "var(--muted-mark)" : "var(--series-1)"} opacity={excluded ? 0.6 : 1}
              />
              <text x={m.l + w + 6} y={top + h / 2 + 4}>{fmtMs(r.median_runtime_ms)}{excluded ? " (excluded)" : ""}</text>
            </g>
          );
        })}
        <line className="axis" x1={m.l} x2={m.l} y1={m.t} y2={H - m.b} />
      </svg>
      {tip.node}
    </div>
  );
}
