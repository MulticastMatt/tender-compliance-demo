"use client";

import { Fragment, useState } from "react";

type Passage = {
  n: number;
  chunk_id: number;
  document: string;
  revision: string;
  role: string;
  vendor: string | null;
  page: number;
  clause_ref: string | null;
  text: string;
  why: string;
};
type GNode = {
  id: string;
  kind: "chunk" | "missing";
  chunk_id?: number;
  n?: number;
  document: string;
  revision?: string;
  role?: string;
  vendor?: string | null;
  label: string;
  text?: string;
  cited: boolean;
};
type GEdge = { src: string; dst: string; rel: string; label: string };
type Answer = {
  question: string;
  answer: string;
  cited: number[];
  facts: string[];
  steps: string[];
  passages: Passage[];
  graph: { nodes: GNode[]; edges: GEdge[] };
};

const SAMPLES = [
  "What changed between rev A and rev B, and does it affect the offer?",
  "Which clauses depend on documents we don't have?",
  "What seal flush plan does each vendor offer, and which one meets the spec?",
  "Which vendor offers the shorter delivery, and is it within the spec?",
];

// Layout constants for the graph view (SVG user units).
const COL_W = 200;
const COL_GAP = 80;
const NODE_H = 46;
const NODE_GAP = 14;
const HEAD_H = 46;

function edgeColor(e: GEdge): string {
  if (e.rel === "REVISED_AS") return "#8b6ce7";
  if (e.rel === "REFERENCES") return e.label === "not in package" ? "#f04438" : "#989da8";
  if (e.label.startsWith("compliant")) return "#12b76a";
  if (e.label.startsWith("non")) return "#f04438";
  if (e.label.startsWith("partial")) return "#f79009";
  return "#8b6ce7";
}

function columnKey(n: GNode): string {
  return n.kind === "missing" ? "~missing" : `${n.document}|${n.revision}`;
}

function columnOrder(n: GNode): string {
  const role = n.kind === "missing" ? "9" : n.role === "spec" ? "1" : n.role === "offer" ? "2" : "3";
  return `${role}|${n.vendor ?? ""}|${n.document}|${n.revision ?? ""}`;
}

function GraphView({
  graph,
  selected,
  onSelect,
}: {
  graph: Answer["graph"];
  selected: number | null;
  onSelect: (chunkId: number) => void;
}) {
  const cols = new Map<string, GNode[]>();
  [...graph.nodes]
    .sort((a, b) => columnOrder(a).localeCompare(columnOrder(b)))
    .forEach((n) => {
      const k = columnKey(n);
      if (!cols.has(k)) cols.set(k, []);
      cols.get(k)!.push(n);
    });
  const keys = [...cols.keys()];
  // Barycenter ordering: each node sits near the rows of the nodes it is linked to in columns
  // already placed, so edges run mostly straight. Unlinked nodes go to the bottom.
  const neighbours = new Map<string, string[]>();
  graph.edges.forEach((e) => {
    neighbours.set(e.src, [...(neighbours.get(e.src) ?? []), e.dst]);
    neighbours.set(e.dst, [...(neighbours.get(e.dst) ?? []), e.src]);
  });
  const row = new Map<string, number>();
  const pos = new Map<string, { x: number; y: number; col: number }>();
  keys.forEach((k, ci) => {
    const placed = (n: GNode) => (neighbours.get(n.id) ?? []).filter((id) => row.has(id)).map((id) => row.get(id)!);
    const score = (n: GNode) => {
      const r = placed(n);
      if (r.length) return r.reduce((a, b) => a + b, 0) / r.length;
      return (neighbours.get(n.id)?.length ? 500 : 1000) + (n.cited ? 0 : 100);
    };
    cols
      .get(k)!
      .sort((a, b) => score(a) - score(b) || (a.label > b.label ? 1 : -1))
      .forEach((n, ri) => {
        row.set(n.id, ri);
        pos.set(n.id, { x: ci * (COL_W + COL_GAP), y: HEAD_H + ri * (NODE_H + NODE_GAP), col: ci });
      });
  });
  const rows = Math.max(...keys.map((k) => cols.get(k)!.length), 1);
  const width = keys.length * COL_W + (keys.length - 1) * COL_GAP;
  const nodesBottom = HEAD_H + rows * (NODE_H + NODE_GAP);
  // Edges that skip over a column run in their own lane below the nodes, so they never cross a box.
  const longEdges = graph.edges.filter((e) => {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    return a && b && Math.abs(b.col - a.col) > 1;
  });
  const lane = new Map(longEdges.map((e, i) => [e, nodesBottom + 10 + i * 18]));
  const height = nodesBottom + (longEdges.length ? 20 + longEdges.length * 18 : 0);

  return (
    <div className="graph-wrap">
      <svg viewBox={`-8 -8 ${width + 16} ${height + 16}`} width={width + 16} role="img" aria-label="Graph path">
        <defs>
          {["#8b6ce7", "#f04438", "#989da8", "#12b76a", "#f79009"].map((c) => (
            <marker key={c} id={`arrow-${c.slice(1)}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
              <path d="M 0 0 L 10 5 L 0 10 z" fill={c} />
            </marker>
          ))}
        </defs>
        {keys.map((k, ci) => {
          const first = cols.get(k)![0];
          const title =
            first.kind === "missing"
              ? "Not in package"
              : `${first.document} rev ${first.revision}`;
          const sub = first.kind === "missing" ? "cited, never supplied" : first.vendor || first.role;
          return (
            <g key={k} transform={`translate(${ci * (COL_W + COL_GAP)}, 0)`}>
              <text className="g-col-title" x={0} y={14}>{title}</text>
              <text className="g-col-sub" x={0} y={32}>{sub}</text>
            </g>
          );
        })}
        {graph.edges.map((e, i) => {
          const a = pos.get(e.src);
          const b = pos.get(e.dst);
          if (!a || !b) return null;
          const color = edgeColor(e);
          const forward = b.col >= a.col;
          const x1 = a.x + (forward ? COL_W : 0);
          const x2 = b.x + (forward ? 0 : COL_W);
          const y1 = a.y + NODE_H / 2;
          const y2 = b.y + NODE_H / 2;
          const laneY = lane.get(e);
          let d: string;
          let lx = (x1 + x2) / 2;
          let ly = (y1 + y2) / 2 - 6;
          if (laneY !== undefined) {
            const g1 = x1 + (forward ? COL_GAP / 2 : -COL_GAP / 2);
            const g2 = x2 + (forward ? -COL_GAP / 2 : COL_GAP / 2);
            const r = 10;
            const s1 = forward ? 1 : -1;
            d =
              `M ${x1} ${y1} H ${g1 - s1 * r} Q ${g1} ${y1} ${g1} ${y1 + r} V ${laneY - r} ` +
              `Q ${g1} ${laneY} ${g1 + s1 * r} ${laneY} H ${g2 - s1 * r} Q ${g2} ${laneY} ${g2} ${laneY - r} ` +
              `V ${y2 + r} Q ${g2} ${y2} ${g2 + s1 * r} ${y2} H ${x2}`;
            lx = (g1 + g2) / 2;
            ly = laneY - 5;
          } else {
            const bend = a.col === b.col ? 60 : Math.max(40, Math.abs(x2 - x1) / 2);
            const c1 = x1 + (forward ? bend : -bend);
            const c2 = x2 + (forward ? -bend : bend);
            d = `M ${x1} ${y1} C ${c1} ${y1}, ${c2} ${y2}, ${x2} ${y2}`;
          }
          return (
            <g key={i}>
              <path
                d={d}
                fill="none"
                stroke={color}
                strokeWidth={1.6}
                strokeDasharray={e.rel === "REFERENCES" ? "5 4" : undefined}
                markerEnd={`url(#arrow-${color.slice(1)})`}
                opacity={0.9}
              />
              <text className="g-edge" x={lx} y={ly} textAnchor="middle" fill={color}>
                {e.rel === "CHECKED" ? e.label : e.rel === "REVISED_AS" ? e.label : e.label || "cites"}
              </text>
            </g>
          );
        })}
        {graph.nodes.map((n) => {
          const p = pos.get(n.id)!;
          const isSel = n.chunk_id !== undefined && n.chunk_id === selected;
          const cls = ["g-node", n.kind, n.cited ? "cited" : "", isSel ? "selected" : ""].join(" ");
          return (
            <g
              key={n.id}
              className={cls}
              transform={`translate(${p.x}, ${p.y})`}
              onClick={() => n.chunk_id && onSelect(n.chunk_id)}
            >
              <rect width={COL_W} height={NODE_H} rx={10} />
              <text x={12} y={19} className="g-label">
                {n.n ? `[${n.n}] ` : ""}
                {n.label.length > 22 ? `${n.label.slice(0, 22)}…` : n.label}
              </text>
              <text x={12} y={35} className="g-text">
                {n.kind === "missing" ? "referenced, not supplied" : (n.text ?? "").slice(0, 30) + ((n.text ?? "").length > 30 ? "…" : "")}
              </text>
              <title>{n.text ?? n.label}</title>
            </g>
          );
        })}
      </svg>
      <div className="g-legend muted">
        <span><i style={{ background: "#8b6ce7" }} /> revised as</span>
        <span><i style={{ background: "#12b76a" }} /> checked: compliant</span>
        <span><i style={{ background: "#f79009" }} /> partial</span>
        <span><i style={{ background: "#f04438" }} /> non-compliant / missing</span>
        <span><i style={{ background: "#989da8" }} /> cites</span>
        <span>Lime outline: cited in the answer. Click a box to see its page.</span>
      </div>
    </div>
  );
}

function AnswerText({ text, onCite }: { text: string; onCite: (n: number) => void }) {
  const parts = text.split(/(\[\d+\])/g);
  return (
    <div className="answer-text">
      {parts.map((part, i) => {
        const m = part.match(/^\[(\d+)\]$/);
        return m ? (
          <button key={i} className="cite" onClick={() => onCite(Number(m[1]))}>
            {m[1]}
          </button>
        ) : (
          <Fragment key={i}>{part}</Fragment>
        );
      })}
    </div>
  );
}

export default function AskTender({ api, tenderId }: { api: string; tenderId: number }) {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<Answer | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<number | null>(null);

  async function ask(q: string) {
    if (!q.trim()) return;
    setQuestion(q);
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${api}/tenders/${tenderId}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: q }),
      });
      if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
      const a = (await res.json()) as Answer;
      setResult(a);
      const first = a.cited[0] ? a.passages[a.cited[0] - 1] : null;
      setSelected(first ? first.chunk_id : null);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  const selPassage = result?.passages.find((p) => p.chunk_id === selected) ?? null;

  return (
    <>
      <h2>Ask the tender</h2>
      <form
        className="card row ask-form"
        onSubmit={(e) => {
          e.preventDefault();
          ask(question);
        }}
      >
        <input
          className="ask-input"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about the specs and offers, e.g. what changed in rev B?"
        />
        <button className="primary" disabled={busy}>
          {busy ? "Thinking…" : "Ask"}
        </button>
        <div className="chips">
          {SAMPLES.map((s) => (
            <button type="button" key={s} className="chip" onClick={() => ask(s)} disabled={busy}>
              {s}
            </button>
          ))}
        </div>
      </form>
      {error && <p className="error">{error}</p>}

      {result && (
        <div className="ask-result">
          <div className="card answer">
            <div className="muted small">Answer</div>
            <AnswerText
              text={result.answer}
              onCite={(n) => {
                const p = result.passages[n - 1];
                if (p) setSelected(p.chunk_id);
              }}
            />
            {result.facts.length > 0 && (
              <div className="facts">
                <div className="muted small">Facts computed by code</div>
                <ul>
                  {result.facts.map((f) => (
                    <li key={f}>{f}</li>
                  ))}
                </ul>
              </div>
            )}
            <div className="steps">
              <div className="muted small">How it got there</div>
              <ol>
                {result.steps.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ol>
            </div>
          </div>

          <div className="card">
            <div className="muted small">Graph path: passages used, and the edges followed between them</div>
            <GraphView graph={result.graph} selected={selected} onSelect={setSelected} />
          </div>

          {selPassage && (
            <div className="card ask-page">
              <div className="row">
                <span className="tag">[{selPassage.n}]</span>
                <strong>
                  {selPassage.document} rev {selPassage.revision}
                </strong>
                <span className="muted">
                  {selPassage.vendor ? `${selPassage.vendor}, ` : ""}page {selPassage.page}
                  {selPassage.clause_ref ? `, clause ${selPassage.clause_ref}` : ""}. Found because: {selPassage.why}.
                </span>
              </div>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={`${api}/chunks/${selPassage.chunk_id}/page.png`}
                alt={`Page ${selPassage.page} of ${selPassage.document} rev ${selPassage.revision}`}
              />
            </div>
          )}

          <details className="card">
            <summary>All {result.passages.length} passages</summary>
            <ol className="passages">
              {result.passages.map((p) => (
                <li key={p.n} className={result.cited.includes(p.n) ? "cited" : ""}>
                  <button className="link" onClick={() => setSelected(p.chunk_id)}>
                    [{p.n}] {p.document} rev {p.revision}, page {p.page}
                    {p.clause_ref ? `, clause ${p.clause_ref}` : ""}
                  </button>
                  <span className="muted"> · {p.why}</span>
                  <div>{p.text}</div>
                </li>
              ))}
            </ol>
          </details>
        </div>
      )}
    </>
  );
}
