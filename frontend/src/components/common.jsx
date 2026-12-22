import { useState } from "react";
import { statusInfo } from "../format.js";

export function Chip({ status, label }) {
  const [tone, icon, text] = statusInfo(status);
  return (
    <span className={`chip ${tone}`} title={text}>
      <span className="dot" aria-hidden="true" />
      <span aria-hidden="true">{icon}</span>
      {label ?? text}
    </span>
  );
}

export function useTooltip() {
  const [tip, setTip] = useState(null);
  const show = (event, content) => setTip({ x: event.clientX, y: event.clientY, content });
  const hide = () => setTip(null);
  const node = tip ? (
    <div className="tooltip" style={{ left: tip.x + 14, top: tip.y + 14 }} role="tooltip">
      {tip.content}
    </div>
  ) : null;
  return { show, hide, node };
}

export function ErrorNotice({ error }) {
  if (!error) return null;
  return <div className="notice error">{String(error.message || error)}</div>;
}

export function Loading({ text = "Loading…" }) {
  return <div className="muted">{text}</div>;
}
