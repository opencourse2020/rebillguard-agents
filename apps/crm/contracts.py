"""Wire contracts for commercial roles. No model response can grant authority."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field

from apps.agents.registry import Envelope, Schema

Phase = Literal["market", "research", "qualify", "verify"]
Verdict = Literal["verified", "more_research_required", "conflict_detected", "rejected"]
Ref = Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]


class CommercialInput(Schema):
    batch_id: UUID
    prospect_id: UUID | None
    phase: Phase
    complexity: Literal["routine", "standard", "complex"] = "routine"
    evidence_refs: list[Ref] = Field(max_length=20)


class MarketPlan(Schema):
    segment: str = Field(max_length=100)
    hypothesis: str = Field(max_length=240)
    suggested_queries: list[Annotated[str, Field(max_length=100)]] = Field(max_length=4)
    exclusions: list[Annotated[str, Field(max_length=100)]] = Field(max_length=4)
    opportunity: Literal["high", "medium", "low", "unknown"]
    uncertainties: list[Annotated[str, Field(max_length=120)]] = Field(max_length=4)
    batch_cap: int = Field(strict=True, ge=1, le=50)


class ResearchAdvice(Schema):
    needs_research: bool
    missing: list[
        Literal[
            "identity", "ltl", "brokerage", "size", "contact", "rebill", "operating"
        ]
    ] = Field(max_length=7)


class QualificationAdvice(Schema):
    score: int = Field(strict=True, ge=0, le=100)
    explanation: str = Field(max_length=180)


class ReviewAdvice(Schema):
    verdict: Verdict


class CommercialOutput(Envelope):
    evidence_refs: list[Ref] = Field(max_length=20)
    proposed_actions: list[Literal[False]] = Field(max_length=0)


class MarketOutput(CommercialOutput):
    result: MarketPlan


class ResearchOutput(CommercialOutput):
    result: ResearchAdvice


class QualificationOutput(CommercialOutput):
    result: QualificationAdvice


class VerificationOutput(CommercialOutput):
    result: ReviewAdvice
