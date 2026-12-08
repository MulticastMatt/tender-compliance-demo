"""The document graph: revisions, supersession and cross-references.

Vector search alone cannot tell revision B from revision D, or notice that a clause says
"per spec 1234-A" when 1234-A is not in the package. These edges let retrieval follow
authority instead of similarity:

    (document rev D) -SUPERSEDES-> (document rev C)
    (chunk)          -REFERENCES-> (document 1234-A)  or  dst_key='1234-A' if missing (ghost spec)
    (chunk)          -PART_OF----> (document)
"""

from __future__ import annotations

import itertools
import json
import re

# "per spec 1234-A", "Specification No. PS-001", "refer to document DS-22 rev 3",
# plus common standards such as "API 610", "ASME B16.5", "ISO 5199".
_DOC_REF = re.compile(
    r"\b(?:spec(?:ification)?|document|doc\.|datasheet|drawing|dwg\.?)\s*(?:no\.?|number|#)?\s*"
    r"([A-Z0-9][A-Z0-9][A-Z0-9\-./]*[A-Z0-9])",
    re.IGNORECASE,
)
_STD_REF = re.compile(r"\b(API|ASME|ISO|IEC|EN|DIN|ASTM|NACE)\s+([A-Z]?\d[\w.\-]*)")


def find_references(text: str) -> list[str]:
    """Return cited document identifiers in reading order, without duplicates."""
    found: list[str] = []
    for m in _DOC_REF.finditer(text):
        ident = m.group(1).upper().rstrip(".")
        if any(ch.isdigit() for ch in ident) and ident not in found:
            found.append(ident)
    for m in _STD_REF.finditer(text):
        ident = f"{m.group(1).upper()} {m.group(2).upper().rstrip('.')}"
        if ident not in found:
            found.append(ident)
    return found


def revision_key(rev: str) -> tuple:
    """Order revisions like engineers do: 0 < 1 < 2, A < B < C, and letters after numbers
    are treated as later issue series only by position within the same style."""
    rev = rev.strip().upper()
    if rev.isdigit():
        return (0, int(rev), "")
    m = re.match(r"^([A-Z]+)(\d*)$", rev)
    if m:
        return (1, len(m.group(1)), m.group(1) + m.group(2).zfill(4))
    return (2, 0, rev)


def link_revisions(conn, tender_id: int, document_id: int) -> None:
    """Create SUPERSEDES edges between revisions of the same document number."""
    doc = conn.execute("SELECT doc_number, revision FROM documents WHERE id=%s", (document_id,)).fetchone()
    siblings = conn.execute(
        "SELECT id, revision FROM documents WHERE tender_id=%s AND doc_number=%s",
        (tender_id, doc["doc_number"]),
    ).fetchall()
    ordered = sorted(siblings, key=lambda r: revision_key(r["revision"]))
    conn.execute(
        "DELETE FROM edges WHERE tender_id=%s AND rel='SUPERSEDES' AND src_id = ANY(%s)",
        (tender_id, [r["id"] for r in siblings]),
    )
    for older, newer in itertools.pairwise(ordered):
        conn.execute(
            "INSERT INTO edges (tender_id, src_type, src_id, rel, dst_type, dst_id) "
            "VALUES (%s,'document',%s,'SUPERSEDES','document',%s)",
            (tender_id, newer["id"], older["id"]),
        )


def link_references(conn, tender_id: int, chunk_rows: list[dict]) -> None:
    """Create REFERENCES edges from chunks to the documents they cite."""
    for ch in chunk_rows:
        for ident in find_references(ch["text"]):
            target = conn.execute(
                "SELECT id FROM documents WHERE tender_id=%s AND upper(doc_number)=%s "
                "ORDER BY id DESC LIMIT 1",
                (tender_id, ident),
            ).fetchone()
            # Published standards (API, ASME, ISO...) are external references, not documents we
            # expect inside the package, so they never count as missing.
            kind = "standard" if _STD_REF.fullmatch(ident) else "document"
            conn.execute(
                "INSERT INTO edges (tender_id, src_type, src_id, rel, dst_type, dst_id, dst_key, props) "
                "VALUES (%s,'chunk',%s,'REFERENCES','document',%s,%s,%s::jsonb)",
                (tender_id, ch["id"], target["id"] if target else None, ident, json.dumps({"kind": kind})),
            )


def resolve_ghosts(conn, tender_id: int, document_id: int) -> int:
    """When a newly uploaded document matches an earlier unresolved reference, resolve it."""
    doc = conn.execute("SELECT doc_number FROM documents WHERE id=%s", (document_id,)).fetchone()
    cur = conn.execute(
        "UPDATE edges SET dst_id=%s WHERE tender_id=%s AND rel='REFERENCES' "
        "AND dst_id IS NULL AND dst_key=%s",
        (document_id, tender_id, doc["doc_number"].upper()),
    )
    return cur.rowcount


def current_document_ids(conn, tender_id: int, role: str | None = None) -> list[int]:
    """Documents that no later revision supersedes. Retrieval defaults to these."""
    sql = (
        "SELECT d.id FROM documents d WHERE d.tender_id=%s "
        "AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.rel='SUPERSEDES' "
        "AND e.dst_type='document' AND e.dst_id=d.id)"
    )
    params: list = [tender_id]
    if role:
        sql += " AND d.role=%s"
        params.append(role)
    return [r["id"] for r in conn.execute(sql, params).fetchall()]


def reference_register(conn, tender_id: int) -> list[dict]:
    """Every cited identifier and whether it was found in the package."""
    return conn.execute(
        "SELECT e.dst_key AS cited, e.props->>'kind' AS kind, e.dst_id IS NOT NULL AS resolved, "
        "count(*) AS citations, min(c.page) AS first_page, d.filename AS cited_from "
        "FROM edges e JOIN chunks c ON c.id=e.src_id JOIN documents d ON d.id=c.document_id "
        "WHERE e.tender_id=%s AND e.rel='REFERENCES' "
        "GROUP BY e.dst_key, e.props->>'kind', e.dst_id IS NOT NULL, d.filename "
        "ORDER BY resolved, kind, cited",
        (tender_id,),
    ).fetchall()


def unresolved_references_for_chunk(conn, chunk_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT dst_key FROM edges WHERE rel='REFERENCES' AND src_type='chunk' "
        "AND src_id=%s AND dst_id IS NULL AND props->>'kind' = 'document'",
        (chunk_id,),
    ).fetchall()
    return [r["dst_key"] for r in rows]
