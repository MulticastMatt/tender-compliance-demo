"""Ask the tender: question answering over the document graph (GraphRAG).

1. Search: hybrid search (vectors + keywords) finds seed passages in the current revisions.
2. Walk: code follows graph edges one hop from each seed:
   - REVISION: the same clause in other revisions of the same document (SUPERSEDES edges)
   - REFERENCES: the document a passage cites, or a "missing" node if it is not in the package
   - CHECKED: the latest compliance run links each spec clause to the offer passage it was
     judged against, with the verdict
3. Facts: code computes what similarity cannot: clause-by-clause differences between
   revisions, and which clauses cite documents the package does not contain.
4. Answer: Claude answers from the numbered passages only and cites them as [n]. Code keeps
   only citations that exist; an answer with none is replaced by "not found".

The response carries the passages, the facts, the steps taken and the subgraph, so a reviewer
can see the path behind every answer.
"""

from __future__ import annotations

import logging
import re

from pydantic import BaseModel, Field

from . import graph
from .config import settings
from .retrieval import hybrid_search

log = logging.getLogger("uvicorn.error")

MAX_PASSAGES = 18
_REVISION_Q = re.compile(
    r"\b(rev(ision)?s?|chang\w*|differ\w*|amend\w*|supersed\w*|updat\w*|new|old)\b", re.I
)
_MISSING_Q = re.compile(r"\b(missing|referenc\w*|cite[sd]?|depend\w*|not in|datasheets?|absent)\b", re.I)

ASK_SYSTEM = """You answer questions about an industrial tender package (client specifications and
supplier offers) for a bid engineer.
- Use only the numbered passages and the facts computed by code. Facts are exact; rely on them.
- Cite every claim inline with passage numbers in square brackets, e.g. [2] or [3][5].
- If the passages do not answer the question, say so plainly instead of guessing.
- Do not convert units or do arithmetic yourself.
- Be brief: two to six sentences, or a short list. Name clauses, documents and revisions."""


class TenderAnswer(BaseModel):
    answer: str = Field(description="The answer, citing passages inline as [n]")
    cited: list[int] = Field(description="Passage numbers the answer relies on")


def _chunk(conn, chunk_id: int) -> dict | None:
    return conn.execute(
        "SELECT c.id, c.document_id, c.page, c.clause_ref, c.text, d.doc_number, d.revision, "
        "d.role, d.filename, COALESCE(d.vendor, '') AS vendor "
        "FROM chunks c JOIN documents d ON d.id=c.document_id WHERE c.id=%s",
        (chunk_id,),
    ).fetchone()


class _Context:
    def __init__(self, conn):
        self.conn = conn
        self.passages: dict[int, dict] = {}  # chunk id -> passage, in insertion order
        self.missing: dict[str, dict] = {}
        self.edges: list[dict] = []
        self.steps: list[str] = []

    def add(self, chunk_id: int, why: str) -> bool:
        if chunk_id in self.passages:
            return True
        if len(self.passages) >= MAX_PASSAGES:
            return False
        row = _chunk(self.conn, chunk_id)
        if row:
            self.passages[chunk_id] = {**dict(row), "why": why}
        return row is not None

    def number(self, chunk_id: int) -> int:
        """Passage number as shown to the model (1-based, insertion order)."""
        return list(self.passages).index(chunk_id) + 1

    def edge(self, src: str, dst: str, rel: str, label: str = "") -> None:
        e = {"src": src, "dst": dst, "rel": rel, "label": label}
        if e not in self.edges:
            self.edges.append(e)


def _revisions(ctx: _Context, tender_id: int, seed: dict) -> int:
    """The same clause in other revisions of the document, where its wording differs."""
    if not seed["clause_ref"]:
        return 0
    rows = ctx.conn.execute(
        "SELECT c.id, c.text, d.revision FROM chunks c JOIN documents d ON d.id=c.document_id "
        "WHERE d.tender_id=%s AND d.doc_number=%s AND c.clause_ref=%s AND c.id<>%s",
        (tender_id, seed["doc_number"], seed["clause_ref"], seed["id"]),
    ).fetchall()
    n = 0
    for r in sorted(rows, key=lambda r: graph.revision_key(r["revision"])):
        if _norm(r["text"]) == _norm(seed["text"]):
            continue  # unchanged wording adds nothing
        if ctx.add(r["id"], f"same clause in revision {r['revision']}, worded differently"):
            older, newer = sorted(
                [(r["revision"], r["id"]), (seed["revision"], seed["id"])],
                key=lambda x: graph.revision_key(x[0]),
            )
            ctx.edge(f"c{older[1]}", f"c{newer[1]}", "REVISED_AS", f"rev {older[0]} → {newer[0]}")
            n += 1
    return n


def _references(ctx: _Context, seed: dict) -> int:
    rows = ctx.conn.execute(
        "SELECT dst_id, dst_key, props->>'kind' AS kind FROM edges "
        "WHERE src_type='chunk' AND src_id=%s AND rel='REFERENCES'",
        (seed["id"],),
    ).fetchall()
    n = 0
    for r in rows:
        if r["kind"] != "document":
            continue
        if r["dst_id"] is None:
            ctx.missing.setdefault(r["dst_key"], {"key": r["dst_key"]})
            ctx.edge(f"c{seed['id']}", f"m{r['dst_key']}", "REFERENCES", "not in package")
            n += 1
            continue
        hits = hybrid_search(ctx.conn, seed["text"], [r["dst_id"]], limit=1)
        if hits and ctx.add(hits[0]["id"], f"cited by clause {seed['clause_ref']}"):
            ctx.edge(f"c{seed['id']}", f"c{hits[0]['id']}", "REFERENCES", r["dst_key"])
            n += 1
    return n


def _checks(ctx: _Context, tender_id: int, seed: dict) -> int:
    """Follow the latest compliance run: spec clause <-> offer passage it was judged on."""
    run = ctx.conn.execute(
        "SELECT max(id) AS id FROM runs WHERE tender_id=%s AND finished_at IS NOT NULL", (tender_id,)
    ).fetchone()
    if not run or not run["id"]:
        return 0
    col = "r.chunk_id" if seed["role"] == "spec" else "v.citation_chunk_id"
    rows = ctx.conn.execute(
        "SELECT r.chunk_id AS spec_chunk, v.citation_chunk_id AS offer_chunk, "
        "COALESCE((SELECT corrected_status FROM corrections k WHERE k.verdict_id=v.id "
        "ORDER BY k.id DESC LIMIT 1), v.status) AS status "
        f"FROM verdicts v JOIN requirements r ON r.id=v.requirement_id WHERE v.run_id=%s AND {col}=%s",
        (run["id"], seed["id"]),
    ).fetchall()
    n = 0
    for r in rows:
        if not r["offer_chunk"]:
            continue
        other = r["offer_chunk"] if seed["role"] == "spec" else r["spec_chunk"]
        why = f"compliance check: {r['status'].replace('_', '-')}"
        if ctx.add(other, why):
            ctx.edge(f"c{r['spec_chunk']}", f"c{r['offer_chunk']}", "CHECKED", r["status"].replace("_", "-"))
            n += 1
    return n


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def revision_facts(ctx: _Context, tender_id: int) -> list[str]:
    """Clause-by-clause differences between consecutive revisions of each document, in code."""
    docs = ctx.conn.execute(
        "SELECT id, doc_number, revision, role FROM documents WHERE tender_id=%s", (tender_id,)
    ).fetchall()
    by_number: dict[str, list[dict]] = {}
    for d in docs:
        by_number.setdefault(d["doc_number"], []).append(d)
    facts = []
    for number, revs in sorted(by_number.items()):
        revs.sort(key=lambda d: graph.revision_key(d["revision"]))
        for old, new in zip(revs, revs[1:], strict=False):
            a = _clauses(ctx.conn, old["id"])
            b = _clauses(ctx.conn, new["id"])
            changed = [c for c in b if c in a and _norm(a[c]["text"]) != _norm(b[c]["text"])]
            added = [c for c in b if c not in a]
            removed = [c for c in a if c not in b]
            if not (changed or added or removed):
                facts.append(
                    f"{number} rev {old['revision']} → rev {new['revision']}: no clause text changed."
                )
                continue
            for c in changed:
                if not (
                    ctx.add(a[c]["id"], f"clause {c} as written in rev {old['revision']}")
                    and ctx.add(b[c]["id"], f"clause {c} as written in rev {new['revision']}")
                ):
                    continue
                ctx.edge(
                    f"c{a[c]['id']}",
                    f"c{b[c]['id']}",
                    "REVISED_AS",
                    f"rev {old['revision']} → {new['revision']}",
                )
                facts.append(
                    f"{number} rev {old['revision']} → rev {new['revision']}: clause {c} changed "
                    f"[{ctx.number(a[c]['id'])}] → [{ctx.number(b[c]['id'])}]."
                )
            for c in added:
                if not ctx.add(b[c]["id"], f"clause {c} added in rev {new['revision']}"):
                    continue
                facts.append(f"{number} rev {new['revision']}: clause {c} added [{ctx.number(b[c]['id'])}].")
            for c in removed:
                if not ctx.add(a[c]["id"], f"clause {c} removed after rev {old['revision']}"):
                    continue
                facts.append(
                    f"{number} rev {new['revision']}: clause {c} removed (was [{ctx.number(a[c]['id'])}])."
                )
    return facts


def _clauses(conn, document_id: int) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT id, clause_ref, text FROM chunks WHERE document_id=%s AND clause_ref IS NOT NULL ORDER BY id",
        (document_id,),
    ).fetchall()
    out: dict[str, dict] = {}
    for r in rows:
        out.setdefault(r["clause_ref"], r)
    return out


def missing_facts(ctx: _Context, tender_id: int) -> list[str]:
    facts = []
    seen: set[str] = set()
    for r in graph.reference_register(ctx.conn, tender_id):
        if r["resolved"] or r["kind"] != "document" or r["cited"] in seen:
            continue
        seen.add(r["cited"])
        rows = ctx.conn.execute(
            "SELECT e.src_id FROM edges e WHERE e.tender_id=%s AND e.rel='REFERENCES' AND e.dst_key=%s "
            "AND e.dst_id IS NULL AND e.src_id = ANY(%s)",
            (tender_id, r["cited"], _current_chunk_ids(ctx.conn, tender_id)),
        ).fetchall()
        refs = []
        for row in rows:
            if not ctx.add(row["src_id"], f"cites {r['cited']}, which is not in the package"):
                continue
            ctx.missing.setdefault(r["cited"], {"key": r["cited"]})
            ctx.edge(f"c{row['src_id']}", f"m{r['cited']}", "REFERENCES", "not in package")
            if row["src_id"] in ctx.passages:
                refs.append(f"[{ctx.number(row['src_id'])}]")
        if refs:
            facts.append(f"{r['cited']} is cited by {' '.join(refs)} but is not in the tender package.")
    return facts


def _current_chunk_ids(conn, tender_id: int) -> list[int]:
    ids = graph.current_document_ids(conn, tender_id)
    return [
        r["id"] for r in conn.execute("SELECT id FROM chunks WHERE document_id = ANY(%s)", (ids,)).fetchall()
    ]


def ask(conn, tender_id: int, question: str) -> dict:
    ctx = _Context(conn)
    current = graph.current_document_ids(conn, tender_id)
    seeds = hybrid_search(conn, question, current, limit=6)
    for s in seeds:
        ctx.add(s["id"], "matched the question")
    ctx.steps.append(f"Searched current revisions (vectors + keywords): {len(seeds)} passages.")

    facts: list[str] = []
    if _REVISION_Q.search(question):
        facts += revision_facts(ctx, tender_id)
        ctx.steps.append("Compared every document with its previous revision, clause by clause (code).")
    if _MISSING_Q.search(question):
        facts += missing_facts(ctx, tender_id)
        ctx.steps.append("Listed references to documents that are not in the package (graph).")

    hops = {"revisions": 0, "references": 0, "checks": 0}
    for s in seeds:
        seed = ctx.passages.get(s["id"])
        if not seed:
            continue
        hops["revisions"] += _revisions(ctx, tender_id, seed)
        hops["references"] += _references(ctx, seed)
    # Every current passage in play (seeds and passages the facts pulled in) is linked to the
    # compliance check of the latest run, so answers can say how a clause affects each offer.
    current_set = set(current)
    for p in list(ctx.passages.values()):
        if p["document_id"] in current_set:
            hops["checks"] += _checks(ctx, tender_id, p)
    ctx.steps.append(
        f"Followed graph edges: {hops['revisions']} revision, {hops['references']} reference "
        f"and {hops['checks']} compliance-check links."
    )

    passages = list(ctx.passages.values())
    answer, cited = _answer(question, passages, facts)
    ctx.steps.append(f"Answered from {len(passages)} passages; {len(cited)} cited.")
    return {
        "question": question,
        "answer": answer,
        "cited": cited,
        "facts": facts,
        "steps": ctx.steps,
        "passages": [
            {
                "n": n,
                "chunk_id": p["id"],
                "document": p["doc_number"],
                "revision": p["revision"],
                "role": p["role"],
                "vendor": p["vendor"] or None,
                "page": p["page"],
                "clause_ref": p["clause_ref"],
                "text": p["text"],
                "why": p["why"],
            }
            for n, p in enumerate(passages, start=1)
        ],
        "graph": _subgraph(passages, ctx, cited),
    }


def _answer(question: str, passages: list[dict], facts: list[str]) -> tuple[str, list[int]]:
    if not passages:
        return "Nothing in this tender's documents matches that question.", []
    if settings.llm_provider == "fake":
        lines = list(facts) or [f"[1] {passages[0]['text']}"]
        text = "Offline mode, no model: the most relevant facts and passages are\n" + "\n".join(
            f"- {line}" for line in lines[:6]
        )
        return text, _citations(text, [], len(passages))
    from .llm import structured

    body = "\n\n".join(
        f"[{n}] {p['doc_number']} rev {p['revision']} ({p['role']}"
        + (f", {p['vendor']}" if p["vendor"] else "")
        + f"), page {p['page']}, clause {p['clause_ref'] or '-'}. Found because: {p['why']}.\n{p['text']}"
        for n, p in enumerate(passages, start=1)
    )
    facts_block = "\n".join(f"- {f}" for f in facts) or "- none"
    user = f"Question: {question}\n\nFacts computed by code:\n{facts_block}\n\nPassages:\n{body}"
    parsed, _ = structured(ASK_SYSTEM, user, TenderAnswer, max_tokens=4000)
    cited = _citations(parsed.answer, parsed.cited, len(passages))
    if not cited:
        return "I couldn't find support for an answer in the tender documents.", []
    return parsed.answer, cited


def _citations(text: str, listed: list[int], n_passages: int) -> list[int]:
    """Citation numbers that the answer actually uses and that exist. Code, not the model, decides."""
    inline = {int(m) for m in re.findall(r"\[(\d+)\]", text)}
    return sorted(n for n in inline | set(listed) if 1 <= n <= n_passages and n in inline)


def _subgraph(passages: list[dict], ctx: _Context, cited: list[int]) -> dict:
    cited_ids = {passages[n - 1]["id"] for n in cited}
    nodes = [
        {
            "id": f"c{p['id']}",
            "kind": "chunk",
            "chunk_id": p["id"],
            "n": n,
            "document": p["doc_number"],
            "revision": p["revision"],
            "role": p["role"],
            "vendor": p["vendor"] or None,
            "clause_ref": p["clause_ref"],
            "page": p["page"],
            "label": (p["clause_ref"] and f"Clause {p['clause_ref']}") or p["text"][:28],
            "text": p["text"],
            "cited": p["id"] in cited_ids,
        }
        for n, p in enumerate(passages, start=1)
    ]
    nodes += [
        {"id": f"m{key}", "kind": "missing", "document": key, "label": key, "cited": False}
        for key in ctx.missing
    ]
    ids = {n["id"] for n in nodes}
    edges = [e for e in ctx.edges if e["src"] in ids and e["dst"] in ids]
    return {"nodes": nodes, "edges": edges}
