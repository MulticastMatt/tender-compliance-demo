"""The two agents in this demo.

Rule borrowed from how serious tender tools are built:
    the model reads and locates, code computes, humans decide.

1. Requirement extractor: turns spec blocks into a typed "requirement spine".
2. Compliance checker: for one requirement, retrieves evidence from the current revision of
   the offer and judges it. It must cite an evidence passage or answer "unresolved".

With LLM_PROVIDER=fake, simple deterministic heuristics stand in for Claude so the whole
pipeline runs offline (useful for tests, CI, and demos without AWS credentials).
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor

from .config import settings
from .models import ComplianceJudgment, ExtractedRequirement, RequirementList
from .units import unit_facts

log = logging.getLogger("uvicorn.error")

EXTRACT_SYSTEM = """You extract requirements from industrial specifications.
Return only requirements that a supplier's offer could comply with or not: statements using
shall, must, required, minimum, maximum, or a stated value. Quote the requirement text exactly.
Do not invent values. If a value is not stated, set required_value to null."""

CHECK_SYSTEM = """You check one requirement from a client specification against evidence passages
from a supplier's offer. Judge only from the evidence given.
- compliant: the evidence clearly meets the requirement.
- partial: the evidence meets part of it, or meets it with a stated deviation.
- non_compliant: the evidence clearly contradicts it.
- unresolved: the evidence does not establish an answer. Prefer this over guessing.
Set evidence_id to the id of the passage you relied on.
Do not convert units or do arithmetic yourself. When code supplies unit facts, rely on them: they
are exact. You still decide which quantity in the evidence answers the requirement (for example
design pressure, not test pressure). Quote offered_value as written in the evidence."""

_VALUE_RE = re.compile(
    r"((?:class|pn|schedule|sch)\s*\d+|\d+(?:[.,]\d+)?\s*(?:bar[g]?|psi[g]?|mm|in|kw|hp|rpm|"
    r"°c|degc|°f|m3/h|m³/h|l/s|hz|v|%|years?|months?))",
    re.IGNORECASE,
)
_REQ_WORDS = re.compile(r"\b(shall|must|required|minimum|maximum|not exceed|at least)\b", re.IGNORECASE)


def extract_requirements(blocks: list[dict]) -> list[tuple[dict, ExtractedRequirement]]:
    """blocks: chunk rows from one spec. Returns (chunk_row, requirement) pairs, in block order."""
    candidates = [b for b in blocks if _REQ_WORDS.search(b["text"])]

    def one(block: dict) -> list[ExtractedRequirement]:
        if settings.llm_provider == "fake":
            return _fake_extract(block)
        from .llm import structured

        user = f"Clause {block.get('clause_ref') or '(none)'}:\n\n{block['text']}"
        parsed, _ = structured(EXTRACT_SYSTEM, user, RequirementList, max_tokens=4000)
        log.info("extracted clause %s: %d requirement(s)", block.get("clause_ref"), len(parsed.requirements))
        return parsed.requirements

    with ThreadPoolExecutor(max_workers=settings.llm_concurrency) as pool:
        results = list(pool.map(one, candidates))
    return [(block, r) for block, reqs in zip(candidates, results, strict=True) for r in reqs]


def _fake_extract(block: dict) -> list[ExtractedRequirement]:
    m = _VALUE_RE.search(block["text"])
    value = m.group(1) if m else None
    unit = None
    if value:
        um = re.search(r"[a-z°³/%]+$", value.lower())
        unit = um.group(0) if um and not value.lower().startswith(("class", "pn", "sch")) else None
    return [
        ExtractedRequirement(
            clause_ref=block.get("clause_ref"),
            text=block["text"],
            parameter=None,
            required_value=value,
            unit=unit,
        )
    ]


def check_requirement(requirement: dict, evidence: list[dict], ghost_refs: list[str]) -> ComplianceJudgment:
    """Judge one requirement. `evidence` are retrieved offer chunks with ids."""
    if not evidence:
        return ComplianceJudgment(
            status="unresolved",
            offered_value=None,
            evidence_id=None,
            rationale="No passage in the current offer addresses this.",
        )
    facts = unit_facts(requirement["text"], evidence)
    if settings.llm_provider == "fake":
        judgment = _fake_check(requirement, evidence, facts)
    else:
        from .llm import structured

        # Passages are numbered 1..n in the prompt rather than by database id, so the same
        # documents give the same prompt in any tender (and hit the response cache).
        n_of = {e["id"]: n for n, e in enumerate(evidence, start=1)}
        passages = "\n\n".join(
            f"[id={n}] {e['filename']} rev {e['revision']}, page {e['page']}:\n{e['text']}"
            for n, e in enumerate(evidence, start=1)
        )
        note = ""
        if ghost_refs:
            note = (
                "\nNote: this requirement cites documents that are not in the tender package: "
                + ", ".join(ghost_refs)
                + ". If the answer depends on them, say unresolved."
            )
        if facts:
            note += "\nUnit facts computed by code from the evidence:\n" + "\n".join(
                f"- [id={n_of[eid]}] {fact}" for eid, fact in facts
            )
        user = (
            f"Requirement (clause {requirement.get('clause_ref') or 'n/a'}):\n"
            f"{requirement['text']}\n{note}\n\nEvidence from the offer:\n{passages}"
        )
        judgment, _ = structured(CHECK_SYSTEM, user, ComplianceJudgment, max_tokens=4000)
        log.info("checked clause %s: %s", requirement.get("clause_ref"), judgment.status)
        by_n = {n: e["id"] for e, n in ((e, n_of[e["id"]]) for e in evidence)}
        judgment = judgment.model_copy(update={"evidence_id": by_n.get(judgment.evidence_id)})
    # Code, not the model, enforces the citation rule.
    valid_ids = {e["id"] for e in evidence}
    if judgment.status != "unresolved" and judgment.evidence_id not in valid_ids:
        return ComplianceJudgment(
            status="unresolved",
            offered_value=judgment.offered_value,
            evidence_id=None,
            rationale="Model gave a judgment without a valid citation.",
        )
    # Show the reviewer the computed facts behind the cited passage, so the maths is auditable.
    cited_facts = [f for eid, f in facts if eid == judgment.evidence_id]
    if cited_facts and settings.llm_provider != "fake":
        judgment.rationale = f"{judgment.rationale} [Computed: {' '.join(cited_facts)}]"
    return judgment


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s.lower())


def _fake_check(
    requirement: dict, evidence: list[dict], facts: list[tuple[int, str]] | None = None
) -> ComplianceJudgment:
    value = requirement.get("required_value")
    # A bounded requirement ("at least", "not exceed") is decided by the code-computed fact
    # from the best-ranked passage that has one.
    for eid, fact in facts or []:
        if "at least" in fact or "at most" in fact:
            ok = "does NOT meet" not in fact
            return ComplianceJudgment(
                status="compliant" if ok else "non_compliant",
                offered_value=fact.split(" = ")[0].split(";")[0],
                evidence_id=eid,
                rationale=f"Computed: {fact}",
            )
    if value:
        for e in evidence:
            if _norm(value) in _norm(e["text"]):
                return ComplianceJudgment(
                    status="compliant",
                    offered_value=value,
                    evidence_id=e["id"],
                    rationale=f"Offer states {value}.",
                )
        for e in evidence:
            if re.search(r"\b(deviation|exception|not comply|alternative)\b", e["text"], re.IGNORECASE):
                return ComplianceJudgment(
                    status="partial",
                    offered_value=None,
                    evidence_id=e["id"],
                    rationale="Offer lists a deviation for this item.",
                )
    return ComplianceJudgment(
        status="unresolved",
        offered_value=None,
        evidence_id=None,
        rationale="Evidence does not state the required value.",
    )
