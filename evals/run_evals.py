"""Run synthetic tender packages end to end through the API and score them against golden sets.

Usage:
    python evals/run_evals.py                      # sample package, API at http://localhost:8000
    python evals/run_evals.py --package hard       # the harder package
    python evals/run_evals.py --package all        # both
    python evals/run_evals.py --api https://...    # a deployed stack

Scoring is per clause. The model may split one clause into several requirements; the clause
verdict is the most severe of them (non_compliant > partial > unresolved > compliant), which is
how a reviewer reads a clause: one failing value fails it.

Metrics, chosen because accuracy alone hides the failures that matter in tenders:
- accuracy:          clause verdict matches the golden expectation
- unresolved rate:   share of verdicts the system declined to judge (lower is better only if
                     accuracy holds; a system that guesses instead of abstaining is worse)
- citation coverage: share of judged (not unresolved) verdicts that carry a citation
- citation accuracy: share of cited passages that contain the offered value the verdict quotes
- revision checks:   golden rows that pin a spec revision (requirement_contains) or an offer
                     revision (offer_revision) were read from the current revision
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import httpx

HERE = os.path.dirname(__file__)
SAMPLES = os.path.join(HERE, "samples")

# Uploads are ordered as documents would arrive during a real tender: later revisions land
# after the offer has already been received.
PACKAGES = {
    "sample": {
        "name": "Sample cooling water pumps",
        "golden": "sample.jsonl",
        "uploads": [
            ("PS-100_revA.pdf", "spec", "PS-100", "A"),
            ("OF-7_rev0.pdf", "offer", "OF-7", "0"),
            ("PS-100_revB.pdf", "spec", "PS-100", "B"),
        ],
    },
    "hard": {
        "name": "Hard case: hydrocarbon transfer pumps",
        "golden": "hard.jsonl",
        "uploads": [
            ("PS-200_revA.pdf", "spec", "PS-200", "A"),
            ("OF-12_rev0.pdf", "offer", "OF-12", "0"),
            ("PS-200_revB.pdf", "spec", "PS-200", "B"),
            ("OF-12_rev1.pdf", "offer", "OF-12", "1"),
        ],
    },
    "bid": {
        "name": "Bid comparison: hydrocarbon transfer pumps",
        "golden": "bid.jsonl",
        "uploads": [
            ("PS-200_revA.pdf", "spec", "PS-200", "A"),
            ("OF-12_rev0.pdf", "offer", "OF-12", "0", "Acme Pumps"),
            ("PS-200_revB.pdf", "spec", "PS-200", "B"),
            ("OF-12_rev1.pdf", "offer", "OF-12", "1"),
            ("OF-15_rev0.pdf", "offer", "OF-15", "0", "Borealis Flow"),
        ],
    },
}

SEVERITY = {"non_compliant": 3, "partial": 2, "unresolved": 1, "compliant": 0}


def upload(client, tender_id, filename, role, doc_number, revision, vendor=None):
    data = {"role": role, "doc_number": doc_number, "revision": revision}
    if vendor:
        data["vendor"] = vendor
    with open(os.path.join(SAMPLES, filename), "rb") as f:
        r = client.post(
            f"/tenders/{tender_id}/documents",
            files={"file": (filename, f, "application/pdf")},
            data=data,
        )
    r.raise_for_status()
    return r.json()


def run(client, package: str = "sample") -> dict:
    pkg = PACKAGES[package]
    tid = client.post("/tenders", json={"name": pkg["name"]}).json()["id"]
    for spec in pkg["uploads"]:
        upload(client, tid, *spec)
    run_id = client.post(f"/tenders/{tid}/runs", timeout=900).json()["run_id"]
    verdicts = client.get(f"/runs/{run_id}/verdicts").json()
    refs = client.get(f"/tenders/{tid}/references").json()
    return {"tender_id": tid, "run_id": run_id, "verdicts": verdicts, "references": refs}


def load_golden(package: str) -> list[dict]:
    path = os.path.join(HERE, "golden", PACKAGES[package]["golden"])
    return [json.loads(line) for line in open(path) if line.strip()]


def roll_up(verdicts: list[dict]) -> dict:
    """Group verdicts by clause, most severe first. Keys are the clause and, for multi-vendor
    runs, also (offer doc number, clause)."""
    by_clause: dict = {}
    for v in verdicts:
        by_clause.setdefault(v["clause_ref"], []).append(v)
        if v.get("offer_doc"):
            by_clause.setdefault((v["offer_doc"], v["clause_ref"]), []).append(v)
    for vs in by_clause.values():
        vs.sort(key=lambda v: SEVERITY.get(v["status"], 0), reverse=True)
    return by_clause


def score(verdicts: list[dict], golden: list[dict]) -> dict:
    by_clause = roll_up(verdicts)
    multi = len({v.get("offer_doc") for v in verdicts}) > 1
    rows, correct, rev_checks, rev_ok = [], 0, 0, 0
    for g in golden:
        key = (g["offer"], g["clause_ref"]) if (g.get("offer"), g["clause_ref"]) in by_clause else g["clause_ref"]
        vs = by_clause.get(key, [])
        status = vs[0]["status"] if vs else "missing"
        ok = status in g["expected"]
        notes = []
        if "requirement_contains" in g:
            rev_checks += 1
            hit = bool(vs) and all(g["requirement_contains"] in v["requirement"] for v in vs)
            rev_ok += hit
            notes.append("spec rev ok" if hit else "OLD SPEC REV")
        if "offer_revision" in g:
            rev_checks += 1
            hit = bool(vs) and all(str(v["offer_revision"]) == g["offer_revision"] for v in vs)
            rev_ok += hit
            notes.append("offer rev ok" if hit else "OLD OFFER REV")
        correct += ok
        rows.append((g["clause_ref"], "/".join(g["expected"]), status, "ok" if ok else "MISS",
                     ", ".join(notes), len(vs)))
    judged = [v for v in verdicts if v["status"] != "unresolved"]
    cited = [v for v in judged if v.get("cited_text")]
    cite_ok = [
        v for v in cited
        if not v.get("offered_value")
        or v["offered_value"].lower().replace(" ", "") in v["cited_text"].lower().replace(" ", "")
    ]
    return {
        "rows": rows,
        "correct": correct,
        "total": len(golden),
        "accuracy": correct / len(golden) if golden else 0.0,
        "verdict_count": len(verdicts),
        "unresolved_rate": sum(v["status"] == "unresolved" for v in verdicts) / max(len(verdicts), 1),
        "citation_coverage": len(cited) / max(len(judged), 1),
        "citation_accuracy": len(cite_ok) / max(len(cited), 1),
        "revision_checks": (rev_ok, rev_checks),
        "used_current_revision": rev_ok == rev_checks,
    }


def report(package: str, result: dict, s: dict) -> None:
    print(f"== {package}: {PACKAGES[package]['name']}")
    print(f"{'clause':<14}{'expected':<26}{'got':<16}{'':<6}{'n':<4}notes")
    for clause, exp, got, mark, notes, n in s["rows"]:
        print(f"{clause:<14}{exp:<26}{got:<16}{mark:<6}{n:<4}{notes}")
    print()
    print(f"accuracy            {s['correct']}/{s['total']} ({s['accuracy']:.0%})")
    print(f"verdicts            {s['verdict_count']}")
    print(f"unresolved rate     {s['unresolved_rate']:.0%}")
    print(f"citation coverage   {s['citation_coverage']:.0%}")
    print(f"citation accuracy   {s['citation_accuracy']:.0%}")
    ok, n = s["revision_checks"]
    print(f"revision checks     {ok}/{n}")
    ghosts = sorted({r["cited"] for r in result["references"]
                     if not r["resolved"] and r["kind"] == "document"})
    print(f"missing references  {', '.join(ghosts) or 'none'}")
    print()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default=os.getenv("API_URL", "http://localhost:8000"))
    ap.add_argument("--package", choices=[*PACKAGES, "all"], default="sample")
    ap.add_argument("--min-accuracy", type=float, default=0.0,
                    help="Exit non-zero if any package scores below this accuracy (use in CI)")
    args = ap.parse_args()
    packages = list(PACKAGES) if args.package == "all" else [args.package]
    worst = 1.0
    with httpx.Client(base_url=args.api, timeout=120) as client:
        for package in packages:
            result = run(client, package)
            s = score(result["verdicts"], load_golden(package))
            report(package, result, s)
            worst = min(worst, s["accuracy"])
    return 0 if worst >= args.min_accuracy else 1


if __name__ == "__main__":
    sys.exit(main())
