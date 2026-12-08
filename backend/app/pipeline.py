"""Ingestion and compliance runs: the steps wired together."""

from __future__ import annotations

import json
import logging
import os
import shutil
from concurrent.futures import ThreadPoolExecutor

from . import graph
from .agents import check_requirement, extract_requirements
from .config import settings
from .embeddings import embed
from .models import ComplianceJudgment
from .parsing import parse_pdf
from .retrieval import hybrid_search

log = logging.getLogger("uvicorn.error")


def store_file(tender_id: int, filename: str, local_path: str) -> str:
    """Keep the original. S3 when configured (in AWS), a local folder otherwise."""
    key = f"tenders/{tender_id}/{filename}"
    if settings.s3_bucket:
        import boto3

        boto3.client("s3", region_name=settings.aws_region).upload_file(
            local_path, settings.s3_bucket, key, ExtraArgs={"ServerSideEncryption": "aws:kms"}
        )
        return f"s3://{settings.s3_bucket}/{key}"
    dest = os.path.join(settings.storage_dir, key)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(local_path, dest)
    return dest


MAX_VENDORS = 2


class TooManyVendors(ValueError):
    pass


def offer_vendor(conn, tender_id: int, doc_number: str, vendor: str | None) -> str:
    """Vendor for an offer: as given, else the one on an earlier revision, else the doc number.
    A tender compares at most MAX_VENDORS offers (distinct offer document numbers)."""
    doc_number = doc_number.upper()
    rows = conn.execute(
        "SELECT doc_number, vendor FROM documents WHERE tender_id=%s AND role='offer' ORDER BY id",
        (tender_id,),
    ).fetchall()
    known = {r["doc_number"]: r["vendor"] for r in rows}
    if doc_number not in known and len(known) >= MAX_VENDORS:
        raise TooManyVendors(
            f"This demo compares up to {MAX_VENDORS} vendors; the tender already has offers "
            f"{', '.join(sorted(known))}. Upload a new revision of one of them instead."
        )
    return (vendor or "").strip() or known.get(doc_number) or doc_number


def ingest_document(
    conn,
    tender_id: int,
    role: str,
    doc_number: str,
    revision: str,
    filename: str,
    local_path: str,
    vendor: str | None = None,
) -> dict:
    if role == "offer":
        vendor = offer_vendor(conn, tender_id, doc_number, vendor)
    else:
        vendor = None
    blocks, page_count = parse_pdf(local_path)
    storage_key = store_file(tender_id, f"{doc_number}_rev{revision}_{filename}", local_path)
    doc = conn.execute(
        "INSERT INTO documents (tender_id, role, doc_number, revision, filename, storage_key, "
        "page_count, vendor) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (tender_id, role, doc_number.upper(), revision.upper(), filename, storage_key, page_count, vendor),
    ).fetchone()
    vectors = embed([b.text for b in blocks]) if blocks else []
    chunk_rows = []
    for block, vec in zip(blocks, vectors, strict=True):
        row = conn.execute(
            "INSERT INTO chunks (document_id, page, bbox, clause_ref, text, embedding) "
            "VALUES (%s,%s,%s::jsonb,%s,%s,%s::vector) RETURNING id, text",
            (doc["id"], block.page, json.dumps(block.bbox), block.clause_ref, block.text, vec),
        ).fetchone()
        chunk_rows.append(row)
    graph.link_revisions(conn, tender_id, doc["id"])
    graph.link_references(conn, tender_id, chunk_rows)
    resolved = graph.resolve_ghosts(conn, tender_id, doc["id"])
    return {
        "document_id": doc["id"],
        "pages": page_count,
        "chunks": len(chunk_rows),
        "references_resolved": resolved,
        "vendor": vendor,
    }


def ensure_requirements(conn, tender_id: int, spec_id: int) -> int:
    existing = conn.execute(
        "SELECT count(*) AS n FROM requirements WHERE document_id=%s", (spec_id,)
    ).fetchone()["n"]
    if existing:
        return existing
    blocks = conn.execute(
        "SELECT id, page, clause_ref, text FROM chunks WHERE document_id=%s ORDER BY page, id",
        (spec_id,),
    ).fetchall()
    pairs = extract_requirements(blocks)
    for block, req in pairs:
        conn.execute(
            "INSERT INTO requirements (tender_id, document_id, chunk_id, clause_ref, text, "
            "parameter, required_value, unit) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                tender_id,
                spec_id,
                block["id"],
                req.clause_ref or block["clause_ref"],
                req.text,
                req.parameter,
                req.required_value,
                req.unit,
            ),
        )
    return len(pairs)


def _safe_check(job) -> ComplianceJudgment:
    """One failed model call (timeout, throttling) makes that requirement unresolved, not the run."""
    _, req, evidence, ghosts = job
    try:
        return check_requirement(req, evidence, ghosts)
    except Exception as exc:
        log.warning("check failed for clause %s: %s", req.get("clause_ref"), exc)
        return ComplianceJudgment(
            status="unresolved",
            offered_value=None,
            evidence_id=None,
            rationale=f"Model call failed ({type(exc).__name__}); re-run to retry.",
        )


def run_compliance(conn, tender_id: int) -> int:
    """Check every requirement of the current spec(s) against every current offer."""
    model = settings.claude_model if settings.llm_provider != "fake" else "fake"
    run_id = conn.execute(
        "INSERT INTO runs (tender_id, model) VALUES (%s,%s) RETURNING id", (tender_id, model)
    ).fetchone()["id"]
    specs = graph.current_document_ids(conn, tender_id, "spec")
    offers = graph.current_document_ids(conn, tender_id, "offer")
    for spec_id in specs:
        ensure_requirements(conn, tender_id, spec_id)
    reqs = conn.execute(
        "SELECT * FROM requirements WHERE document_id = ANY(%s) ORDER BY id", (specs,)
    ).fetchall()
    # Retrieval needs the database, so it runs first and in order; the model calls then run in
    # parallel (Bedrock latency dominates), and results are written back in order.
    jobs = []
    for offer_id in offers:
        for req in reqs:
            query = " ".join(filter(None, [req["parameter"], req["required_value"], req["text"]]))
            evidence = hybrid_search(conn, query, [offer_id], limit=5)
            ghosts = graph.unresolved_references_for_chunk(conn, req["chunk_id"])
            jobs.append((offer_id, req, evidence, ghosts))
    log.info("run %s: checking %d requirement(s)", run_id, len(jobs))
    with ThreadPoolExecutor(max_workers=settings.llm_concurrency) as pool:
        judgments = list(pool.map(_safe_check, jobs))
    for (offer_id, req, _, _), j in zip(jobs, judgments, strict=True):
        conn.execute(
            "INSERT INTO verdicts (run_id, requirement_id, offer_document_id, status, "
            "offered_value, rationale, citation_chunk_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (run_id, req["id"], offer_id, j.status, j.offered_value, j.rationale, j.evidence_id),
        )
    log.info("run %s: done", run_id)
    conn.execute("UPDATE runs SET finished_at=now() WHERE id=%s", (run_id,))
    return run_id
