"""Bid comparison: the same requirements judged against each vendor's current offer.

Everything here is computed in code from stored verdicts. A clause's verdict for a vendor is the
most severe of its requirements' verdicts, after reviewer corrections, which is how an engineer
reads a bid tabulation: one failing value fails the clause.
"""

from __future__ import annotations

SEVERITY = {"non_compliant": 3, "partial": 2, "unresolved": 1, "compliant": 0}
# Points per clause for the headline score. Unresolved earns nothing until the vendor answers.
POINTS = {"compliant": 1.0, "partial": 0.5, "non_compliant": 0.0, "unresolved": 0.0}


def verdict_rows(conn, run_id: int) -> list[dict]:
    """Every verdict of a run with its requirement, spec and offer context and effective status."""
    rows = conn.execute(
        "SELECT v.id, v.status, v.offered_value, v.rationale, r.id AS requirement_id, r.clause_ref, "
        "r.text AS requirement, r.chunk_id AS spec_chunk_id, sc.page AS spec_page, "
        "sd.doc_number AS spec_doc, sd.revision AS spec_rev, od.id AS offer_id, "
        "od.doc_number AS offer_doc, od.revision AS offer_rev, "
        "COALESCE(od.vendor, od.doc_number) AS vendor, c.id AS cited_chunk_id, "
        "c.page AS cited_page, c.text AS cited_text, t.name AS tender, "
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
    out = []
    for row in rows:
        row = dict(row)
        row["effective"] = row["corrected_status"] or row["status"]
        out.append(row)
    return out


def clause_key(row: dict) -> str:
    return row["clause_ref"] or row["requirement"][:40]


def clause_sort_key(clause: str) -> list:
    return [(0, int(p)) if p.isdigit() else (1, p) for p in clause.split(".")]


def roll_up(rows: list[dict]) -> dict[tuple[str, str], dict]:
    """(offer doc, clause) -> the most severe verdict row for that clause and offer."""
    worst: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["offer_doc"], clause_key(row))
        best = worst.get(key)
        if best is None or SEVERITY[row["effective"]] > SEVERITY[best["effective"]]:
            worst[key] = row
    return worst


def vendors_of(rows: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for r in rows:
        seen.setdefault(
            r["offer_doc"], {"offer": r["offer_doc"], "revision": r["offer_rev"], "vendor": r["vendor"]}
        )
    return sorted(seen.values(), key=lambda v: v["vendor"].lower())


def compare_bids(conn, run_id: int) -> dict:
    rows = verdict_rows(conn, run_id)
    vendors = vendors_of(rows)
    worst = roll_up(rows)
    clauses: dict[str, dict] = {}
    for r in rows:
        clauses.setdefault(clause_key(r), {"clause_ref": r["clause_ref"], "requirement": r["requirement"]})

    table = []
    for clause in sorted(clauses, key=clause_sort_key):
        cells = {}
        for v in vendors:
            w = worst.get((v["offer"], clause))
            cells[v["offer"]] = (
                None
                if w is None
                else {
                    "status": w["effective"],
                    "corrected": w["corrected_status"] is not None,
                    "offered_value": w["offered_value"],
                    "rationale": w["rationale"],
                    "cited_page": w["cited_page"],
                    "cited_chunk_id": w["cited_chunk_id"],
                }
            )
        statuses = {c["status"] for c in cells.values() if c}
        table.append({**clauses[clause], "cells": cells, "differs": len(statuses) > 1})

    summary = []
    for v in vendors:
        cells = [row["cells"][v["offer"]] for row in table if row["cells"].get(v["offer"])]
        counts = {s: sum(c["status"] == s for c in cells) for s in SEVERITY}
        score = sum(POINTS[c["status"]] for c in cells) / len(cells) if cells else 0.0
        summary.append({**v, "clauses": len(cells), "counts": counts, "score": round(score, 3)})
    ranked = sorted(summary, key=lambda s: (-s["score"], s["counts"]["non_compliant"]))
    leader = ranked[0]["offer"] if len(ranked) > 1 and ranked[0]["score"] > ranked[1]["score"] else None
    return {"vendors": summary, "leader": leader, "rows": table}
