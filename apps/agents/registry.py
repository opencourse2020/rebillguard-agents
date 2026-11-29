from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from apps.governance.policy import Action


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SyntheticInput(Schema):
    company: Literal["Example Freight Test Co."] = "Example Freight Test Co."
    evidence: Literal["synthetic LTL rebill", "synthetic missing evidence"] = (
        "synthetic LTL rebill"
    )
    transient_failures: int = Field(default=0, strict=True, ge=0, le=3)
    propose_email: bool = Field(default=False, strict=True)


class Proposal(Schema):
    action_type: Action
    target: Literal["synthetic-demo"] = "synthetic-demo"


class Result(Schema):
    classification: Literal["ltl_review", "insufficient_evidence"]


class Envelope(Schema):
    schema_version: Literal[1] = 1
    task_id: UUID
    status: Literal["ok", "needs_evidence", "blocked", "failed"]
    result: Result
    evidence_refs: list[Literal["fixture:ltl"]] = Field(max_length=1)
    uncertainties: list[Literal["missing_evidence"]] = Field(max_length=1)
    proposed_actions: list[Proposal] = Field(max_length=1)


class TransientFailure(Exception):
    pass


def classify(task_id, data: SyntheticInput, attempt: int) -> Envelope:
    if attempt <= data.transient_failures:
        raise TransientFailure()
    supported = data.evidence == "synthetic LTL rebill"
    return Envelope(
        task_id=task_id,
        status="ok" if supported else "needs_evidence",
        result=Result(
            classification="ltl_review" if supported else "insufficient_evidence"
        ),
        evidence_refs=["fixture:ltl"] if supported else [],
        uncertainties=[] if supported else ["missing_evidence"],
        proposed_actions=[Proposal(action_type=Action.EMAIL)]
        if data.propose_email
        else [],
    )
