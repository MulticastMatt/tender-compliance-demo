"use client";

import { Fragment, useState } from "react";

import AskTender from "./AskTender";

// Local dev: NEXT_PUBLIC_API_URL=http://localhost:8000. In AWS the load balancer serves the
// API at /api on the same origin, so the default needs no configuration.
const API = process.env.NEXT_PUBLIC_API_URL ?? "/api";

type Status = "compliant" | "partial" | "non_compliant" | "unresolved";

type Verdict = {
  id: number;
  status: Status;
  offered_value: string | null;
  rationale: string;
  clause_ref: string | null;
  requirement: string;
  required_value: string | null;
  offer_file: string;
  offer_revision: string;
  offer_doc: string;
  vendor: string;
  cited_page: number | null;
  cited_text: string | null;
  cited_chunk_id: number | null;
  spec_chunk_id: number;
  spec_page: number;
  spec_file: string;
  spec_revision: string;
  corrected_status: Status | null;
};

type Letter = {
  tender: string;
  offer: string | null;
  vendor: string | null;
  vendors: { offer: string; vendor: string }[];
  items: { key: string; clause_ref: string; status: Status; question: string }[];
  missing_documents: Record<string, string[]>;
  markdown: string;
};

type Doc = {
  id: number;
  role: string;
  doc_number: string;
  revision: string;
  filename: string;
  current: boolean;
  vendor: string | null;
};

type Cell = {
  status: Status;
  corrected: boolean;
  offered_value: string | null;
  rationale: string;
  cited_page: number | null;
};
type Comparison = {
  vendors: {
    offer: string;
    revision: string;
    vendor: string;
    clauses: number;
    score: number;
    counts: Record<Status, number>;
  }[];
  leader: string | null;
  rows: { clause_ref: string; requirement: string; differs: boolean; cells: Record<string, Cell | null> }[];
};
type Ref = { cited: string; kind: string; resolved: boolean; citations: number; cited_from: string };

const LABEL: Record<Status, string> = {
  compliant: "Compliant",
  partial: "Partial",
  non_compliant: "Non-compliant",
  unresolved: "Unresolved",
};

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}${path}`, init);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json() as Promise<T>;
}

export default function Home() {
  const [tenderId, setTenderId] = useState<number | null>(null);
  const [tenderName, setTenderName] = useState("");
  const [docs, setDocs] = useState<Doc[]>([]);
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [refs, setRefs] = useState<Ref[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openPage, setOpenPage] = useState<number | null>(null); // verdict id showing its page
  const [runId, setRunId] = useState<number | null>(null);
  const [letter, setLetter] = useState<Letter | null>(null);
  const [letterText, setLetterText] = useState("");
  const [copied, setCopied] = useState(false);
  const [comparison, setComparison] = useState<Comparison | null>(null);

  async function guard(label: string, fn: () => Promise<void>) {
    setBusy(label);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(null);
    }
  }

  async function refreshDocs(id: number) {
    setDocs(await api<Doc[]>(`/tenders/${id}/documents`));
    setRefs(await api<Ref[]>(`/tenders/${id}/references`));
  }

  const createTender = (form: FormData) =>
    guard("Creating tender", async () => {
      const t = await api<{ id: number; name: string }>("/tenders", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: form.get("name") }),
      });
      setTenderId(t.id);
      setTenderName(t.name);
      setVerdicts([]);
      setRunId(null);
      setLetter(null);
      setComparison(null);
      setOpenPage(null);
      await refreshDocs(t.id);
    });

  const upload = (form: FormData) =>
    guard("Parsing and indexing", async () => {
      if (!tenderId) return;
      await api(`/tenders/${tenderId}/documents`, { method: "POST", body: form });
      await refreshDocs(tenderId);
    });

  const runCheck = () =>
    guard("Checking compliance", async () => {
      if (!tenderId) return;
      const { run_id } = await api<{ run_id: number }>(`/tenders/${tenderId}/runs`, { method: "POST" });
      setRunId(run_id);
      setLetter(null);
      setVerdicts(await api<Verdict[]>(`/runs/${run_id}/verdicts`));
      await loadComparison(run_id);
      await refreshDocs(tenderId);
    });

  async function loadComparison(id: number) {
    const c = await api<Comparison>(`/runs/${id}/comparison`);
    setComparison(c.vendors.length > 1 ? c : null);
  }

  const draftLetter = (offer?: string | null) =>
    guard("Drafting clarification letter", async () => {
      if (!runId) return;
      const q = offer ? `?offer=${encodeURIComponent(offer)}` : "";
      const l = await api<Letter>(`/runs/${runId}/clarifications${q}`, { method: "POST" });
      setLetter(l);
      setLetterText(l.markdown);
      setCopied(false);
    });

  const copyLetter = async () => {
    await navigator.clipboard.writeText(letterText);
    setCopied(true);
  };

  const downloadLetter = () => {
    const url = URL.createObjectURL(new Blob([letterText], { type: "text/markdown" }));
    const a = document.createElement("a");
    a.href = url;
    const name = `${letter?.tender || "tender"} ${letter?.vendor || ""}`.trim();
    a.download = `clarifications-${name.replace(/\W+/g, "-").toLowerCase()}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const correct = (v: Verdict, status: Status) =>
    guard("Saving correction", async () => {
      await api(`/verdicts/${v.id}/corrections`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ corrected_status: status }),
      });
      setVerdicts((all) => all.map((x) => (x.id === v.id ? { ...x, corrected_status: status } : x)));
      if (runId && comparison) await loadComparison(runId);
    });

  const multiVendor = new Set(verdicts.map((v) => v.offer_doc)).size > 1;

  const missing = refs.filter((r) => !r.resolved && r.kind === "document");

  return (
    <>
    <header className="topbar">
      <span className="wordmark"><span className="dot" />Tender compliance</span>
      <a className="topbar-link" href="https://github.com/MulticastMatt/tender-compliance-demo" target="_blank" rel="noopener noreferrer">
        Matt Roberts Demonstration
      </a>
    </header>
    <main>
      <span className="pill">Spec compliance review</span>
      <h1>
        Every requirement checked.
        <br />
        <span className="accent">Every answer cited.</span>
      </h1>
      <p className="lede">
        Upload a client specification and a supplier offer. Each requirement is checked against the current
        revision of the offer, and every judgment cites the page it came from.
      </p>

      <div className="card row">
        <form action={createTender} className="row">
          <input name="name" placeholder="Tender name" required />
          <button className="primary">New tender</button>
        </form>
        {tenderId && (
          <span className="current-tender">
            <span className="muted">Current tender</span> <strong>{tenderName}</strong>{" "}
            <span className="muted">#{tenderId}</span>
          </span>
        )}
      </div>

      {tenderId && (
        <>
          <h2>Documents</h2>
          <form action={upload} className="card row">
            <input type="file" name="file" accept="application/pdf" required />
            <select name="role" defaultValue="spec">
              <option value="spec">Specification</option>
              <option value="offer">Offer</option>
              <option value="reference">Reference</option>
            </select>
            <input name="doc_number" placeholder="Doc number, e.g. PS-100" required />
            <input name="vendor" placeholder="Vendor (offers only)" size={18} />
            <input name="revision" placeholder="Revision" defaultValue="0" size={6} />
            <button>Upload</button>
          </form>
          {docs.length > 0 && (
            <table>
              <thead>
                <tr><th>Document</th><th>Revision</th><th>Role</th><th>Vendor</th><th>File</th></tr>
              </thead>
              <tbody>
                {docs.map((d) => (
                  <tr key={d.id}>
                    <td>{d.doc_number}</td>
                    <td>{d.revision} {d.current ? "" : <span className="muted">(superseded)</span>}</td>
                    <td>{d.role}</td>
                    <td>{d.vendor ?? ""}</td>
                    <td className="muted">{d.filename}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {missing.length > 0 && (
            <p>
              <strong>Missing references:</strong> {missing.map((r) => r.cited).join(", ")}. The package cites these
              documents but does not include them, so requirements that depend on them stay unresolved.
            </p>
          )}

          <h2>Compliance</h2>
          <div className="row">
            <button className="primary" onClick={runCheck} disabled={!!busy}>Run compliance check</button>
            {busy && <span className="muted">{busy}...</span>}
            {error && <span className="error">{error}</span>}
          </div>

          {comparison && (
            <>
              <h2>Bid comparison</h2>
              <div className="vendor-cards">
                {comparison.vendors.map((v) => (
                  <div key={v.offer} className={`card vendor-card ${comparison.leader === v.offer ? "leader" : ""}`}>
                    <div className="row">
                      <strong>{v.vendor}</strong>
                      <span className="muted">
                        {v.offer} rev {v.revision}
                      </span>
                      {comparison.leader === v.offer && <span className="pill">Leading</span>}
                    </div>
                    <div className="score">{Math.round(v.score * 100)}%</div>
                    <div className="muted">technical compliance across {v.clauses} clauses</div>
                    <div className="row counts">
                      {(Object.keys(LABEL) as Status[]).map((s) => (
                        <span key={s} className={`badge ${s}`}>
                          {v.counts[s]} {LABEL[s].toLowerCase()}
                        </span>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
              <p className="muted">
                Score: compliant 1, partial ½, non-compliant and unresolved 0, per clause. Your corrections count.
                Highlighted rows are where the vendors differ.
              </p>
              <table className="compare">
                <thead>
                  <tr>
                    <th>Clause</th>
                    <th>Requirement</th>
                    {comparison.vendors.map((v) => (
                      <th key={v.offer}>{v.vendor}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {comparison.rows.map((r) => (
                    <tr key={r.clause_ref} className={r.differs ? "differs" : ""}>
                      <td>{r.clause_ref}</td>
                      <td>{r.requirement}</td>
                      {comparison.vendors.map((v) => {
                        const c = r.cells[v.offer];
                        return (
                          <td key={v.offer}>
                            {c ? (
                              <>
                                <span className={`badge ${c.status}`}>{LABEL[c.status]}</span>
                                {c.corrected && <span className="muted"> (reviewer)</span>}
                                {c.offered_value && <div className="offered">{c.offered_value}</div>}
                                {c.cited_page && <div className="muted">page {c.cited_page}</div>}
                              </>
                            ) : (
                              <span className="muted">Not checked</span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
              <h2>Verdicts and evidence</h2>
            </>
          )}

          {verdicts.length > 0 && (
            <table style={{ marginTop: 12 }}>
              <thead>
                <tr><th>Clause</th><th>Requirement</th><th>Verdict</th><th>Evidence</th><th>Review</th></tr>
              </thead>
              <tbody>
                {verdicts.map((v) => {
                  const shown = v.corrected_status ?? v.status;
                  return (
                    <Fragment key={v.id}>
                    <tr>
                      <td>
                        {v.clause_ref}
                        {multiVendor && <div className="vendor-tag">{v.vendor}</div>}
                      </td>
                      <td>{v.requirement}</td>
                      <td>
                        <span className={`badge ${shown}`}>{LABEL[shown]}</span>
                        {v.corrected_status && <div className="muted">corrected by reviewer</div>}
                        <div className="muted">{v.rationale}</div>
                      </td>
                      <td>
                        {v.cited_text ? (
                          <>
                            <div className="muted">
                              {v.offer_file} rev {v.offer_revision}, page {v.cited_page}
                            </div>
                            <blockquote>{v.cited_text}</blockquote>
                          </>
                        ) : (
                          <div className="muted">No citation</div>
                        )}
                        <button className="link" onClick={() => setOpenPage(openPage === v.id ? null : v.id)}>
                          {openPage === v.id ? "Hide pages" : "Show pages"}
                        </button>
                      </td>
                      <td>
                        <select value={shown} onChange={(e) => correct(v, e.target.value as Status)}>
                          {(Object.keys(LABEL) as Status[]).map((s) => (
                            <option key={s} value={s}>{LABEL[s]}</option>
                          ))}
                        </select>
                      </td>
                    </tr>
                    {openPage === v.id && (
                      <tr>
                        <td colSpan={5} className="page-view">
                          <div className="pages">
                            <figure>
                              <figcaption>
                                <span className="tag">Requirement</span>
                                {v.spec_file} rev {v.spec_revision}, page {v.spec_page}
                              </figcaption>
                              {/* eslint-disable-next-line @next/next/no-img-element */}
                              <img
                                src={`${API}/chunks/${v.spec_chunk_id}/page.png`}
                                alt={`Page ${v.spec_page} of ${v.spec_file} with clause ${v.clause_ref} highlighted`}
                              />
                            </figure>
                            <figure>
                              <figcaption>
                                <span className="tag">Evidence</span>
                                {v.cited_chunk_id
                                  ? `${v.offer_file} rev ${v.offer_revision}, page ${v.cited_page}`
                                  : "No passage in the offer was cited"}
                              </figcaption>
                              {v.cited_chunk_id ? (
                                /* eslint-disable-next-line @next/next/no-img-element */
                                <img
                                  src={`${API}/chunks/${v.cited_chunk_id}/page.png`}
                                  alt={`Page ${v.cited_page} of ${v.offer_file} with the cited passage highlighted`}
                                />
                              ) : (
                                <div className="no-page">Unresolved: a reviewer needs to ask the supplier.</div>
                              )}
                            </figure>
                          </div>
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          )}

          {verdicts.length > 0 && (
            <>
              <h2>Clarification letter</h2>
              <div className="row">
                {multiVendor &&
                  Array.from(new Map(verdicts.map((v) => [v.offer_doc, v.vendor]))).map(([offer, vendor]) => (
                    <button
                      key={offer}
                      className={letter?.offer === offer ? "primary" : ""}
                      onClick={() => draftLetter(offer)}
                      disabled={!!busy}
                    >
                      {letter?.offer === offer ? `Redraft for ${vendor}` : `Draft for ${vendor}`}
                    </button>
                  ))}
                {!multiVendor && (
                  <button className="primary" onClick={() => draftLetter()} disabled={!!busy}>
                    {letter ? "Redraft from current review" : "Draft clarification letter"}
                  </button>
                )}
                <span className="muted">
                  One question per non-compliant, partial or unresolved clause. Your corrections count.
                </span>
              </div>
              {letter && (
                <div className="card letter">
                  <div className="row letter-head">
                    <span className="pill">{letter.items.length} questions</span>
                    {letter.vendor && <strong>{letter.vendor}</strong>}
                    {Object.keys(letter.missing_documents).length > 0 && (
                      <span className="muted">
                        Missing documents are listed in an internal note at the end. Remove it before sending.
                      </span>
                    )}
                    <span className="spacer" />
                    <button onClick={copyLetter}>{copied ? "Copied" : "Copy"}</button>
                    <button onClick={downloadLetter}>Download .md</button>
                  </div>
                  <textarea
                    value={letterText}
                    onChange={(e) => setLetterText(e.target.value)}
                    spellCheck
                    aria-label="Clarification letter draft"
                  />
                  <div className="muted">Draft only. Review and edit before you send it to the supplier.</div>
                </div>
              )}
            </>
          )}

          {docs.length > 0 && <AskTender key={tenderId} api={API} tenderId={tenderId} />}
        </>
      )}
    </main>
    </>
  );
}
