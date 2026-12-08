"""Clarification letter: turn flagged verdicts into technical questions (TQs) for the supplier.

Same rule as the rest of the app: the model writes the wording of each question; code decides
which clauses need one, numbers them, attaches the clause and citation references, and lays
out the letter. A human edits and sends it. Nothing is sent from here.
"""

from __future__ import annotations

import logging
from datetime import date

from pydantic import BaseModel, Field

from . import graph
from .config import settings

log = logging.getLogger("uvicorn.error")

SEVERITY = {"non_compliant": 3, "partial": 2, "unresolved": 1, "compliant": 0}
LABEL = {"non_compliant": "Non-compliant", "partial": "Partial", "unresolved": "Not addressed"}

DRAFT_SYSTEM = """You draft technical clarification questions (TQs) from a buyer's engineer to a
supplier during bid evaluation. Write one question per item, keyed by the item's key.
- Be neutral and specific. Name the clause and the exact value or condition at issue.
- For a deviation or mismatch: ask the supplier to confirm whether they can comply, or to confirm
  it as a formal deviation with any price or schedule impact.
- For something the offer does not address: ask the supplier to confirm compliance or state
  their offer.
- Use only facts given in the item. Do not convert units or invent values.
- One to three sentences. No greeting, no sign-off, no numbering."""


class DraftQuestion(BaseModel):
    key: str = Field(description="The item key, e.g. TQ-01")
    question: str = Field(description="The question to the supplier")


class DraftQuestions(BaseModel):
    questions: list[DraftQuestion]


def _flagged(conn, run_id: int) -> tuple[list[dict], str]:
    """One row per (offer, clause) whose worst effective verdict is not compliant."""
    rows = conn.execute(
        "SELECT v.status, v.offered_value, v.rationale, r.clause_ref, r.text AS requirement, "
        "r.chunk_id AS spec_chunk_id, sc.page AS spec_page, sd.doc_number AS spec_doc, "
        "sd.revision AS spec_rev, od.id AS offer_id, od.doc_number AS offer_doc, "
        "od.revision AS offer_rev, c.page AS cited_page, c.text AS cited_text, t.name AS tender, "
        "(SELECT corrected_status FROM corrections k WHERE k.verdict_id=v.id "
        " ORDER BY k.id DESC LIMIT 1) AS corrected_status "
        "FROM verdicts v JOIN requirements r ON r.id=v.requirement_id "
        "JOIN chunks sc ON sc.id=r.chunk_id JOIN documents sd ON sd.id=sc.document_id "
        "JOIN documents od ON od.id=v.offer_document_id JOIN runs ru ON ru.id=v.run_id "
        "JOIN tenders t ON t.id=ru.tender_id "
        "LEFT JOIN chunks c ON c.id=v.citation_chunk_id "
        "WHERE v.run_id=%s ORDER BY r.id",
        (run_id,),
    ).fetchall()
    by_clause: dict[tuple, dict] = {}
    for row in rows:
        row = dict(row)
        row["effective"] = row["corrected_status"] or row["status"]
        key = (row["offer_id"], row["clause_ref"] or row["requirement"][:40])
        best = by_clause.get(key)
        if best is None or SEVERITY[row["effective"]] > SEVERITY[best["effective"]]:
            by_clause[key] = row
    flagged = [r for r in by_clause.values() if r["effective"] != "compliant"]
    for r in flagged:
        r["missing_refs"] = graph.unresolved_references_for_chunk(conn, r["spec_chunk_id"])
    return flagged, (rows[0]["tender"] if rows else "")


def _without_number(text: str, clause: str | None) -> str:
    return text[len(clause) :].strip() if clause and text.startswith(clause) else text


def _template_question(item: dict) -> str:
    clause = item["clause_ref"] or "this clause"
    req = _without_number(item["requirement"], item["clause_ref"])
    if item["effective"] == "unresolved" or not item["cited_text"]:
        return (
            f'Clause {clause} requires: "{req}" Your offer does not appear to '
            "address this. Please confirm compliance or state what you offer."
        )
    offered = f' Your offer states "{item["offered_value"]}".' if item["offered_value"] else ""
    return (
        f'Clause {clause} requires: "{req}"{offered} Please confirm whether you '
        "can comply, or confirm this as a formal deviation with any price or schedule impact."
    )


def _draft(items: list[dict]) -> dict[str, str]:
    """Question text per key. Claude drafts; any key it misses falls back to a template."""
    questions = {i["key"]: _template_question(i) for i in items}
    if settings.llm_provider == "fake" or not items:
        return questions
    from .llm import structured

    blocks = []
    for i in items:
        finding = f"Finding: {LABEL[i['effective']]}."
        if i["offered_value"]:
            finding += f' Offer states: "{i["offered_value"]}".'
        if i["cited_text"]:
            finding += f' Offer passage: "{i["cited_text"]}".'
        else:
            finding += " No passage in the offer addresses it."
        finding += f" Reviewer note: {i['rationale']}"
        blocks.append(f'[{i["key"]}] Clause {i["clause_ref"]}: "{i["requirement"]}"\n{finding}')
    try:
        parsed, _ = structured(DRAFT_SYSTEM, "\n\n".join(blocks), DraftQuestions, max_tokens=4000)
        for q in parsed.questions:
            if q.key in questions and q.question.strip():
                questions[q.key] = q.question.strip()
    except Exception as exc:  # the letter still works from templates
        log.warning("clarification drafting failed, using templates: %s", exc)
    return questions


def build_letter(conn, run_id: int) -> dict:
    flagged, tender = _flagged(conn, run_id)
    flagged.sort(
        key=lambda r: (
            r["offer_doc"],
            [int(p) if p.isdigit() else p for p in (r["clause_ref"] or "").split(".")],
        )
    )
    for n, item in enumerate(flagged, start=1):
        item["key"] = f"TQ-{n:02d}"
    questions = _draft(flagged)

    items, missing = [], {}
    for i in flagged:
        items.append(
            {
                "key": i["key"],
                "clause_ref": i["clause_ref"],
                "status": i["effective"],
                "requirement": i["requirement"],
                "spec_ref": f"{i['spec_doc']} rev {i['spec_rev']}, page {i['spec_page']}",
                "offer_ref": (
                    f"{i['offer_doc']} rev {i['offer_rev']}, page {i['cited_page']}"
                    if i["cited_text"]
                    else None
                ),
                "offer_text": i["cited_text"],
                "question": questions[i["key"]],
            }
        )
        for ref in i["missing_refs"]:
            missing.setdefault(ref, []).append(i["clause_ref"])
    return {
        "tender": tender,
        "items": items,
        "missing_documents": missing,
        "markdown": _markdown(tender, flagged, items, missing),
    }


def _markdown(tender: str, flagged: list[dict], items: list[dict], missing: dict) -> str:
    out = [f"# Technical clarifications: {tender}", ""]
    if flagged:
        f = flagged[0]
        out += [
            f"**Offer:** {f['offer_doc']} rev {f['offer_rev']}  ",
            f"**Specification:** {f['spec_doc']} rev {f['spec_rev']}  ",
            f"**Date:** {date.today():%d %B %Y}",
            "",
        ]
    if not items:
        out += ["No clarifications needed: every clause was judged compliant.", ""]
    else:
        out += [
            "Thank you for your offer. During technical evaluation we found the points below. "
            "Please answer each one by its TQ number, and confirm any deviation formally with "
            "its price and schedule impact.",
            "",
        ]
    for it in items:
        out += [
            f"## {it['key']} · Clause {it['clause_ref']} · {LABEL[it['status']]}",
            "",
            f'**Requirement** ({it["spec_ref"]}): "{it["requirement"]}"  ',
        ]
        if it["offer_ref"]:
            out.append(f'**Your offer** ({it["offer_ref"]}): "{it["offer_text"]}"  ')
        else:
            out.append("**Your offer:** not addressed.  ")
        out += [f"**Question:** {it['question']}", ""]
    if items:
        out += ["Supplier response: ______________________________", ""]
    if missing:
        out += ["---", "", "### Internal, remove before sending: documents missing from the package", ""]
        for ref, clauses in sorted(missing.items()):
            out.append(
                f"- **{ref}**, cited by clause {', '.join(sorted(set(clauses)))}. "
                "Request it from the client before judging these clauses."
            )
        out.append("")
    return "\n".join(out)
