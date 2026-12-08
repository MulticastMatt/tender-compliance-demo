"""Typed shapes that flow between the pipeline, the LLM and the API."""

from typing import Literal

from pydantic import BaseModel, Field

Status = Literal["compliant", "partial", "non_compliant", "unresolved"]


class Block(BaseModel):
    """A structural piece of a page, with its location for citation."""

    page: int
    bbox: dict[str, float]
    text: str
    clause_ref: str | None = None


class ExtractedRequirement(BaseModel):
    clause_ref: str | None = Field(description="Clause number as printed, e.g. '4.2.1'")
    text: str = Field(description="The requirement sentence, quoted from the source")
    parameter: str | None = Field(description="What is constrained, e.g. 'flange pressure class'")
    required_value: str | None = Field(description="The required value as written, e.g. 'Class 300'")
    unit: str | None = Field(description="Unit of the value if any, e.g. 'bar', 'degC'")


class RequirementList(BaseModel):
    requirements: list[ExtractedRequirement]


class ComplianceJudgment(BaseModel):
    status: Status = Field(
        description="compliant, partial, non_compliant, or unresolved if the evidence "
        "does not establish an answer"
    )
    offered_value: str | None = Field(description="Value the offer states, quoted, if any")
    evidence_id: int | None = Field(
        description="id of the evidence passage that supports the judgment, or null"
    )
    rationale: str = Field(description="One or two sentences explaining the judgment")
