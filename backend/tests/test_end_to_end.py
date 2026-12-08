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
    not (_db_available() and os.path.exists(os.path.join(SAMPLES, "OF-12_rev1.pdf"))),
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


def test_hard_package_reads_current_revisions(tmp_path, monkeypatch):
    """The hard package revises both the spec and the offer. Whatever the model concludes,
    the graph must hand it spec rev B and offer rev 1."""
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        result = evals.run(client, "hard")
    by_clause = evals.roll_up(result["verdicts"])
    assert all("16 weeks" in v["requirement"] for v in by_clause["3.1"])
    assert {str(v["offer_revision"]) for v in result["verdicts"]} == {"1"}
    assert evals.score(result["verdicts"], evals.load_golden("hard"))["used_current_revision"]


def test_clause_roll_up_takes_most_severe():
    evals = _load_eval_module()
    verdicts = [
        {"clause_ref": "2.5", "status": "compliant", "requirement": "IE3"},
        {"clause_ref": "2.5", "status": "non_compliant", "requirement": "400 V 50 Hz"},
        {"clause_ref": "2.5", "status": "unresolved", "requirement": "IP55"},
    ]
    assert evals.roll_up(verdicts)["2.5"][0]["status"] == "non_compliant"
    golden = [{"clause_ref": "2.5", "expected": ["non_compliant", "partial"]}]
    assert evals.score(verdicts, golden)["accuracy"] == 1.0


def test_clarification_letter_from_hard_package(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        result = evals.run(client, "hard")
        run_id = result["run_id"]
        flagged = {v["clause_ref"] for v in result["verdicts"] if v["status"] != "compliant"}
        # A reviewer overrules one verdict; the letter must follow the reviewer.
        v21 = next(v for v in result["verdicts"] if v["clause_ref"] == "2.1")
        client.post(f"/verdicts/{v21['id']}/corrections", json={"corrected_status": "partial"})
        letter = client.post(f"/runs/{run_id}/clarifications").json()
        assert client.post("/runs/999999/clarifications").status_code == 404

    clauses = [i["clause_ref"] for i in letter["items"]]
    assert set(clauses) == flagged | {"2.1"}
    assert [i["key"] for i in letter["items"]] == [f"TQ-{n:02d}" for n in range(1, len(clauses) + 1)]
    assert clauses == sorted(clauses, key=lambda c: [int(p) for p in c.split(".")])
    for item in letter["items"]:
        assert item["question"] and item["spec_ref"].startswith("PS-200 rev B")
    assert "# Technical clarifications" in letter["markdown"]
    assert "TQ-01" in letter["markdown"]


def test_letter_lists_missing_documents_as_internal(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        result = evals.run(client, "sample")
        letter = client.post(f"/runs/{result['run_id']}/clarifications").json()
    assert letter["missing_documents"] == {"DS-22": ["2.5"]}
    assert "Internal, remove before sending" in letter["markdown"]


def test_bid_comparison_two_vendors(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        result = evals.run(client, "bid")
        tid, run_id = result["tender_id"], result["run_id"]
        cmp = client.get(f"/runs/{run_id}/comparison").json()
        # A third vendor is refused; a new revision of an existing vendor is not.
        with open(os.path.join(SAMPLES, "OF-7_rev0.pdf"), "rb") as f:
            third = client.post(
                f"/tenders/{tid}/documents",
                files={"file": ("OF-7_rev0.pdf", f, "application/pdf")},
                data={"role": "offer", "doc_number": "OF-7", "revision": "0", "vendor": "Third"},
            )
        letter_b = client.post(f"/runs/{run_id}/clarifications", params={"offer": "OF-15"}).json()
        letter_default = client.post(f"/runs/{run_id}/clarifications").json()
        docs = client.get(f"/tenders/{tid}/documents").json()

    assert third.status_code == 400 and "up to 2 vendors" in third.json()["detail"]
    assert [v["vendor"] for v in cmp["vendors"]] == ["Acme Pumps", "Borealis Flow"]
    # Vendor name carries over to OF-12 rev 1, which was uploaded without one.
    assert {d["revision"]: d["vendor"] for d in docs if d["doc_number"] == "OF-12"} == {
        "0": "Acme Pumps",
        "1": "Acme Pumps",
    }
    clauses = [r["clause_ref"] for r in cmp["rows"]]
    assert clauses == ["2.1", "2.2", "2.3", "2.4", "2.5", "2.6", "3.1", "3.2"]
    for row in cmp["rows"]:
        assert set(row["cells"]) == {"OF-12", "OF-15"}
    for v in cmp["vendors"]:
        assert v["clauses"] == 8 and 0.0 <= v["score"] <= 1.0
    # Only the current revision of each vendor's offer was judged.
    assert {(v["offer_doc"], str(v["offer_revision"])) for v in result["verdicts"]} == {
        ("OF-12", "1"),
        ("OF-15", "0"),
    }
    assert letter_b["vendor"] == "Borealis Flow" and "**To:** Borealis Flow" in letter_b["markdown"]
    assert letter_default["offer"] == "OF-12"
    assert {v["offer"] for v in letter_b["vendors"]} == {"OF-12", "OF-15"}


def test_ask_the_tender_walks_the_graph(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    from fastapi.testclient import TestClient

    from app.main import app

    evals = _load_eval_module()
    with TestClient(app) as client:
        bid = evals.run(client, "bid")
        changed = client.post(
            f"/tenders/{bid['tender_id']}/ask",
            json={"question": "What changed between rev A and rev B, and does it affect the offer?"},
        ).json()
        sample = evals.run(client, "sample")
        missing = client.post(
            f"/tenders/{sample['tender_id']}/ask",
            json={"question": "Which clauses depend on documents we don't have?"},
        ).json()
        assert client.post(f"/tenders/{bid['tender_id']}/ask", json={"question": " "}).status_code == 400
        assert client.post("/tenders/999999/ask", json={"question": "x"}).status_code == 404

    # Code found the clause that changed between spec revisions...
    assert any("PS-200 rev A → rev B: clause 3.1 changed" in f for f in changed["facts"])
    by_id = {n["id"]: n for n in changed["graph"]["nodes"]}
    rels = {
        (by_id[e["src"]].get("clause_ref"), e["rel"], by_id[e["dst"]].get("document"))
        for e in changed["graph"]["edges"]
    }
    # ...followed it from rev A to rev B, and from rev B to both vendors' offers via the last run.
    assert ("3.1", "REVISED_AS", "PS-200") in rels
    assert ("3.1", "CHECKED", "OF-12") in rels and ("3.1", "CHECKED", "OF-15") in rels
    # Citations are only ever passage numbers that exist.
    assert all(1 <= n <= len(changed["passages"]) for n in changed["cited"])
    assert changed["steps"] and changed["answer"]

    assert any("DS-22" in f for f in missing["facts"])
    assert any(n["kind"] == "missing" and n["document"] == "DS-22" for n in missing["graph"]["nodes"])


def test_citations_are_enforced_in_code():
    from app.ask import _citations

    assert _citations("Delivery tightened [2] and Acme fails [9]. See [x].", [2, 3, 9], 5) == [2]
    assert _citations("No citations here.", [1], 5) == []
