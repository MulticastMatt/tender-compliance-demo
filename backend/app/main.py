"""HTTP API for the review app."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import graph
from .ask import ask
from .clarify import build_letter
from .compare import compare_bids
from .config import settings
from .db import connect
from .models import Status
from .pipeline import TooManyVendors, ingest_document, run_compliance
from .render import local_copy, render_highlight

log = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.init_schema:
        import psycopg

        with psycopg.connect(settings.database_url, autocommit=True) as conn:
            conn.execute((Path(__file__).parent / "schema.sql").read_text())
    yield


app = FastAPI(title="Tender compliance demo", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routes are served at / (local dev) and at /api (behind the load balancer in AWS,
# which sends /api/* to this service and everything else to the web app).
api = APIRouter()


class NewTender(BaseModel):
    name: str


class Question(BaseModel):
    question: str


class Correction(BaseModel):
    corrected_status: Status
    note: str | None = None


@api.get("/health")
def health():
    return {"ok": True}


@api.post("/tenders")
def create_tender(body: NewTender):
    with connect() as conn:
        return conn.execute(
            "INSERT INTO tenders (name) VALUES (%s) RETURNING id, name", (body.name,)
        ).fetchone()


@api.get("/tenders/{tender_id}/documents")
def list_documents(tender_id: int):
    with connect() as conn:
        current = set(graph.current_document_ids(conn, tender_id))
        rows = conn.execute(
            "SELECT id, role, doc_number, revision, filename, page_count, vendor FROM documents "
            "WHERE tender_id=%s ORDER BY doc_number, revision",
            (tender_id,),
        ).fetchall()
        return [dict(r, current=r["id"] in current) for r in rows]


@api.post("/tenders/{tender_id}/documents")
async def upload_document(
    tender_id: int,
    file: UploadFile = File(...),
    role: str = Form(...),
    doc_number: str = Form(...),
    revision: str = Form("0"),
    vendor: str | None = Form(None),
):
    if role not in ("spec", "offer", "reference"):
        raise HTTPException(400, "role must be spec, offer or reference")
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Only PDF files are supported in this demo")
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(await file.read())
        path = tmp.name
    try:
        with connect() as conn:
            return ingest_document(
                conn, tender_id, role, doc_number, revision, os.path.basename(file.filename), path, vendor
            )
    except TooManyVendors as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        os.unlink(path)


@api.post("/tenders/{tender_id}/runs")
def start_run(tender_id: int):
    # Return failures as JSON from inside the route so CORS headers are kept and the UI shows
    # the real error instead of the browser's opaque "Failed to fetch".
    try:
        with connect() as conn:
            return {"run_id": run_compliance(conn, tender_id)}
    except Exception as exc:
        log.exception("run failed for tender %s", tender_id)
        raise HTTPException(502, f"Run failed: {type(exc).__name__}: {exc}") from exc


@api.get("/runs/{run_id}/verdicts")
def get_verdicts(run_id: int):
    with connect() as conn:
        return conn.execute(
            "SELECT v.id, v.status, v.offered_value, v.rationale, r.clause_ref, "
            "r.text AS requirement, r.required_value, od.filename AS offer_file, "
            "od.doc_number AS offer_doc, COALESCE(od.vendor, od.doc_number) AS vendor, "
            "od.revision AS offer_revision, c.page AS cited_page, c.bbox AS cited_bbox, "
            "c.text AS cited_text, c.id AS cited_chunk_id, "
            "r.chunk_id AS spec_chunk_id, sc.page AS spec_page, sd.filename AS spec_file, "
            "sd.revision AS spec_revision, "
            "(SELECT corrected_status FROM corrections k WHERE k.verdict_id=v.id "
            " ORDER BY k.id DESC LIMIT 1) AS corrected_status "
            "FROM verdicts v JOIN requirements r ON r.id=v.requirement_id "
            "JOIN documents od ON od.id=v.offer_document_id "
            "LEFT JOIN chunks c ON c.id=v.citation_chunk_id "
            "JOIN chunks sc ON sc.id=r.chunk_id JOIN documents sd ON sd.id=sc.document_id "
            "WHERE v.run_id=%s ORDER BY r.id, vendor",
            (run_id,),
        ).fetchall()


def _require_run(conn, run_id: int) -> None:
    if not conn.execute("SELECT 1 FROM runs WHERE id=%s", (run_id,)).fetchone():
        raise HTTPException(404, "No such run")


@api.post("/runs/{run_id}/clarifications")
def draft_clarifications(run_id: int, offer: str | None = None):
    """Draft a clarification letter for one supplier (offer doc number; default the first)
    from this run's flagged verdicts. Reviewer corrections count. The letter is returned for a
    human to edit and send."""
    with connect() as conn:
        _require_run(conn, run_id)
        return build_letter(conn, run_id, offer)


@api.get("/runs/{run_id}/comparison")
def bid_comparison(run_id: int):
    """Bid tabulation: each clause's verdict per vendor, and a score per vendor."""
    with connect() as conn:
        _require_run(conn, run_id)
        return compare_bids(conn, run_id)


@api.post("/tenders/{tender_id}/ask")
def ask_the_tender(tender_id: int, body: Question):
    """Answer a question from the tender's documents by walking the document graph."""
    question = body.question.strip()
    if not question:
        raise HTTPException(400, "Ask a question")
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM tenders WHERE id=%s", (tender_id,)).fetchone():
            raise HTTPException(404, "No such tender")
        try:
            return ask(conn, tender_id, question[:500])
        except Exception as exc:
            log.exception("ask failed for tender %s", tender_id)
            raise HTTPException(502, f"Ask failed: {type(exc).__name__}: {exc}") from exc


@api.get("/chunks/{chunk_id}/page.png")
def cited_page_image(chunk_id: int):
    """The page a chunk came from, with the chunk's region highlighted."""
    with connect() as conn:
        row = conn.execute(
            "SELECT c.page, c.bbox, d.storage_key FROM chunks c "
            "JOIN documents d ON d.id=c.document_id WHERE c.id=%s",
            (chunk_id,),
        ).fetchone()
    if not row:
        raise HTTPException(404, "No such chunk")
    with local_copy(row["storage_key"]) as path:
        png = render_highlight(path, row["page"], row["bbox"])
    return Response(png, media_type="image/png", headers={"Cache-Control": "max-age=3600"})


@api.get("/tenders/{tender_id}/references")
def get_reference_register(tender_id: int):
    with connect() as conn:
        return graph.reference_register(conn, tender_id)


@api.post("/verdicts/{verdict_id}/corrections")
def correct(verdict_id: int, body: Correction):
    with connect() as conn:
        return conn.execute(
            "INSERT INTO corrections (verdict_id, corrected_status, note) VALUES (%s,%s,%s) RETURNING id",
            (verdict_id, body.corrected_status, body.note),
        ).fetchone()


@api.get("/tenders/{tender_id}/eval-cases")
def export_eval_cases(tender_id: int):
    """Every human correction becomes a regression case (JSON Lines)."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT DISTINCT ON (v.requirement_id, v.offer_document_id) r.clause_ref, "
            "r.text AS requirement, r.required_value, od.doc_number AS offer, "
            "k.corrected_status AS expected_status, k.note "
            "FROM corrections k JOIN verdicts v ON v.id=k.verdict_id "
            "JOIN requirements r ON r.id=v.requirement_id "
            "JOIN documents od ON od.id=v.offer_document_id "
            "WHERE r.tender_id=%s ORDER BY v.requirement_id, v.offer_document_id, k.id DESC",
            (tender_id,),
        ).fetchall()
    return "\n".join(json.dumps(r, default=str) for r in rows)


app.include_router(api)
app.include_router(api, prefix="/api")
