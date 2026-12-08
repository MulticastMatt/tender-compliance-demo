"""Full pipeline against a real Postgres with pgvector, using the offline fake model.

Skipped when no database is reachable. Generate the sample PDFs first:
    python evals/make_sample_docs.py
"""

import importlib.util
import json
import os

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SAMPLES = os.path.join(ROOT, "evals", "samples")


def _db_available() -> bool:
    try:
        import psycopg

        from app.config import settings

        with psycopg.connect(settings.database_url, connect_timeout=2):
            return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not (_db_available() and os.path.exists(os.path.join(SAMPLES, "OF-7_rev0.pdf"))),
    reason="needs Postgres with pgvector and generated sample PDFs",
)


def _load_eval_module():
    spec = importlib.util.spec_from_file_location("run_evals", os.path.join(ROOT, "evals", "run_evals.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_sample_tender_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        result = evals.run(client)

    by_clause = {v["clause_ref"]: v for v in result["verdicts"]}
    # The graph made retrieval use revision B, not superseded revision A.
    assert "Class 300" in by_clause["2.2"]["requirement"]
    assert by_clause["2.2"]["status"] == "compliant"
    assert by_clause["2.2"]["cited_page"] == 1
    # The deviation is surfaced, not hidden.
    assert by_clause["2.4"]["status"] in ("partial", "non_compliant")
    # DS-22 is cited but missing: it appears in the reference register as unresolved.
    missing = {r["cited"] for r in result["references"] if not r["resolved"] and r["kind"] == "document"}
    assert missing == {"DS-22"}
    # Every judged verdict carries a citation.
    for v in result["verdicts"]:
        if v["status"] != "unresolved":
            assert v["cited_text"]

    # The cited page renders as an image with the box drawn on it.
    chunk_id = by_clause["2.2"]["cited_chunk_id"]
    with TestClient(app) as client:
        img = client.get(f"/chunks/{chunk_id}/page.png")
        assert client.get("/chunks/999999/page.png").status_code == 404
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.content[:8] == b"\x89PNG\r\n\x1a\n"

    golden = [json.loads(x) for x in open(os.path.join(ROOT, "evals", "golden", "sample.jsonl"))]
    scores = evals.score(result["verdicts"], golden)
    assert scores["used_current_revision"]
