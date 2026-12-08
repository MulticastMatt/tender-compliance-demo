"""Hybrid retrieval: keyword (Postgres full-text) + vector (pgvector), fused with
reciprocal rank fusion, restricted to current revisions by the graph.

Why both: embeddings capture meaning but blur identifiers ("P-101" vs "P-110",
"Class 150" vs "Class 300"). Keyword search catches exact identifiers.
"""

from __future__ import annotations

from .embeddings import embed


def rrf(ranked_lists: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal rank fusion. Each list holds ids, best first. Returns (id, score), best first."""
    scores: dict[int, float] = {}
    for lst in ranked_lists:
        for rank, item in enumerate(lst):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))


def hybrid_search(
    conn, query: str, document_ids: list[int], limit: int = 6, per_list: int = 20
) -> list[dict]:
    if not document_ids:
        return []
    [qvec] = embed([query])
    vector_ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM chunks WHERE document_id = ANY(%s) AND embedding IS NOT NULL "
            "ORDER BY embedding <=> %s::vector LIMIT %s",
            (document_ids, qvec, per_list),
        ).fetchall()
    ]
    keyword_ids = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM chunks WHERE document_id = ANY(%s) "
            "AND tsv @@ websearch_to_tsquery('english', %s) "
            "ORDER BY ts_rank_cd(tsv, websearch_to_tsquery('english', %s)) DESC LIMIT %s",
            (document_ids, query, query, per_list),
        ).fetchall()
    ]
    fused = rrf([vector_ids, keyword_ids])[:limit]
    if not fused:
        return []
    ids = [i for i, _ in fused]
    rows = {
        r["id"]: r
        for r in conn.execute(
            "SELECT c.id, c.document_id, c.page, c.bbox, c.clause_ref, c.text, d.filename, "
            "d.doc_number, d.revision FROM chunks c JOIN documents d ON d.id=c.document_id "
            "WHERE c.id = ANY(%s)",
            (ids,),
        ).fetchall()
    }
    return [dict(rows[i], score=s) for i, s in fused if i in rows]
