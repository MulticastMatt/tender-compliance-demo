"""Run the sample tender end to end through the API and score it against the golden set.

Usage:
    python evals/run_evals.py                      # API at http://localhost:8000
    python evals/run_evals.py --api https://...    # a deployed stack

Metrics, chosen because accuracy alone hides the failures that matter in tenders:
- accuracy:          verdict status matches the golden expectation
- unresolved rate:   share of verdicts the system declined to judge (lower is better only if
                     accuracy holds; a system that guesses instead of abstaining is worse)
- citation coverage: share of judged (not unresolved) verdicts that carry a citation
- citation accuracy: share of cited passages that contain the offered value the verdict quotes
- revision check:    did clause 2.2 use rev B (Class 300) rather than superseded rev A?
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

HERE = os.path.dirname(__file__)
SAMPLES = os.path.join(HERE, "samples")


def upload(client, tender_id, filename, role, doc_number, revision):
    with open(os.path.join(SAMPLES, filename), "rb") as f:
        r = client.post(
            f"/tenders/{tender_id}/documents",
            files={"file": (filename, f, "application/pdf")},
            data={"role": role, "doc_number": doc_number, "revision": revision},
        )
    r.raise_for_status()
    return r.json()


def run(client) -> dict:
    tender = client.post("/tenders", json={"name": "Sample cooling water pumps"}).json()
    tid = tender["id"]
    # Rev A first, then rev B arrives mid-tender, as it would in real life.
    upload(client, tid, "PS-100_revA.pdf", "spec", "PS-100", "A")
    upload(client, tid, "OF-7_rev0.pdf", "offer", "OF-7", "0")
    upload(client, tid, "PS-100_revB.pdf", "spec", "PS-100", "B")
    run_id = client.post(f"/tenders/{tid}/runs", timeout=900).json()["run_id"]
    verdicts = client.get(f"/runs/{run_id}/verdicts").json()
    refs = client.get(f"/tenders/{tid}/references").json()
    return {"tender_id": tid, "run_id": run_id, "verdicts": verdicts, "references": refs}


def score(verdicts: list[dict], golden: list[dict]) -> dict:
    by_clause = {v["clause_ref"]: v for v in verdicts}
    rows, correct = [], 0
    for g in golden:
        v = by_clause.get(g["clause_ref"])
        status = v["status"] if v else "missing"
        ok = status in g["expected"]
        correct += ok
        rows.append((g["clause_ref"], "/".join(g["expected"]), status, "ok" if ok else "MISS"))
    judged = [v for v in verdicts if v["status"] != "unresolved"]
    cited = [v for v in judged if v.get("cited_text")]
    cite_ok = [
        v for v in cited
        if not v.get("offered_value")
        or v["offered_value"].lower().replace(" ", "") in v["cited_text"].lower().replace(" ", "")
    ]
    req_22 = by_clause.get("2.2", {}).get("requirement", "")
    return {
        "rows": rows,
        "accuracy": correct / len(golden) if golden else 0.0,
        "unresolved_rate": sum(v["status"] == "unresolved" for v in verdicts) / max(len(verdicts), 1),
        "citation_coverage": len(cited) / max(len(judged), 1),
        "citation_accuracy": len(cite_ok) / max(len(cited), 1),
        "used_current_revision": "Class 300" in req_22,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default=os.getenv("API_URL", "http://localhost:8000"))
    ap.add_argument("--golden", default=os.path.join(HERE, "golden", "sample.jsonl"))
    ap.add_argument("--min-accuracy", type=float, default=0.0,
                    help="Exit non-zero below this accuracy (use in CI)")
    args = ap.parse_args()
    golden = [json.loads(line) for line in open(args.golden) if line.strip()]
    with httpx.Client(base_url=args.api, timeout=120) as client:
        result = run(client)
    s = score(result["verdicts"], golden)
    print(f"{'clause':<8}{'expected':<26}{'got':<16}")
    for clause, exp, got, mark in s["rows"]:
        print(f"{clause:<8}{exp:<26}{got:<16}{mark}")
    print()
    print(f"accuracy            {s['accuracy']:.0%}")
    print(f"unresolved rate     {s['unresolved_rate']:.0%}")
    print(f"citation coverage   {s['citation_coverage']:.0%}")
    print(f"citation accuracy   {s['citation_accuracy']:.0%}")
    print(f"used current rev    {s['used_current_revision']}")
    ghosts = sorted({r["cited"] for r in result["references"]
                     if not r["resolved"] and r["kind"] == "document"})
    print(f"missing references  {', '.join(ghosts) or 'none'}")
    return 0 if s["accuracy"] >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
