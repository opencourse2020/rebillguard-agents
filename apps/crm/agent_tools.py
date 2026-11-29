"""Bounded CRM views and proposal validation for the registered commercial roles."""

from typing import Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.utils import timezone
from pydantic import Field

from apps.agents.registry import Schema
from apps.core.controls import Denied
from apps.core.models import BusinessObjective
from apps.memory import services as memory
from apps.orchestration.models import AgentTask, State

from . import qualification
from .models import ProofState
from .schemas import ContactCandidate
from .services import suppressions_for
from .workflow import job_for


class JobInput(Schema):
    pass


class EvidenceInput(Schema):
    claim: Literal[
        "identity",
        "country",
        "ltl",
        "brokerage",
        "size",
        "contact",
        "rebill",
        "operating",
        "any",
    ] = "any"
    limit: int = Field(default=6, ge=1, le=8, strict=True)


class ClaimProposal(Schema):
    evidence_id: UUID
    claim: Literal["identity", "ltl", "brokerage", "size", "rebill", "operating"]
    value: str = Field(min_length=1, max_length=160)


class Receipt(Schema):
    admissible: bool


class MarketContext(Schema):
    objective: str
    market: str
    count: int
    max_candidates: int
    target_usd: str
    original_period: str
    by_status: dict[str, int]


class ProspectView(Schema):
    company: str
    domain: str
    status: str
    country: str


class ProspectProof(Schema):
    id: UUID
    claim: str
    value: str | None
    state: str
    source: str


class Proofs(Schema):
    evidence: list[ProspectProof] = Field(max_length=8)


class ScoreView(Schema):
    score: int
    priority: str
    blockers: list[str]
    components: dict[str, int]


def bound_job(ctx):
    task = AgentTask.objects.filter(
        pk=ctx.task_id,
        scope=ctx.scope,
        state=State.RUNNING,
        attempts=ctx.attempt,
        lease_until__gt=timezone.now(),
        task_type=ctx.path[-1],
        correlation_id=ctx.correlation_id,
    ).first()
    if not task:
        raise Denied("crm_task_denied")
    return job_for(task)


def market_context(args, job):
    objective = BusinessObjective.objects.filter(key="original-target").first()
    rows = job.batch.candidates.select_related("record__prospect")[:50]
    stats = {}
    count = 0
    for entry in rows:
        p = entry.record.prospect
        state = p.status if p else "identity_conflict"
        stats[state] = stats.get(state, 0) + 1
        count += 1
    return MarketContext(
        objective=job.batch.objective,
        market=job.batch.market,
        count=count,
        by_status=stats,
        max_candidates=job.batch.constraints["max_candidates"],
        target_usd=str(objective.target_amount) if objective else "12000.00",
        original_period=(
            f"{objective.period_start} through {objective.period_end}"
            if objective and objective.period_start and objective.period_end
            else "unconfirmed"
        ),
    )


def get_prospect(args, job):
    p = job.prospect
    return ProspectView(
        company=p.legal_name, domain=p.domain, status=p.status, country=p.country
    )


def get_evidence(args, job):
    found = job.prospect.evidence.filter(source__scope=job.batch.scope).select_related(
        "source"
    )
    if args.claim != "any":
        found = found.filter(claim=args.claim)
    return Proofs(
        evidence=[
            ProspectProof(
                id=e.pk,
                claim=e.claim,
                value=e.value if e.claim != "contact" else None,
                state=e.state,
                source=e.source.category,
            )
            for e in found.order_by("-observed_at", "claim", "pk")[: args.limit]
        ]
    )


def duplicates(args, job):
    return Receipt(admissible=not job.prospect.identity_conflict)


def research_request(args, job):
    approved = job.batch.candidates.filter(
        record__prospect=job.prospect,
        record__source__category__in={"fixture", "approved_seed"},
    ).exists()
    return Receipt(admissible=bool(approved and job.prospect.domain))


def claim_proposal(args, job):
    admitted = job.prospect.evidence.filter(
        pk=args.evidence_id,
        source__scope=job.batch.scope,
        claim=args.claim,
        value=args.value,
    ).exists()
    return Receipt(admissible=admitted)


def contact_proposal(args, job):
    published = job.prospect.evidence.filter(
        pk=args.evidence_id,
        source__scope=job.batch.scope,
        claim="contact",
        value=args.address,
        state=ProofState.VERIFIED,
        expires_at__gt=timezone.now(),
        source__category__in={"company_page", "fixture_page"},
    ).exists()
    return Receipt(admissible=published)


def score(args, job):
    data, _ = qualification.snapshot(job.prospect)
    return ScoreView(**{key: data[key] for key in ScoreView.model_fields})


def suppression(args, job):
    p = job.prospect
    return Receipt(
        admissible=not suppressions_for(
            p, list(p.contacts.values_list("address", flat=True))
        ).exists()
    )


def retrieve_memory(args, job):
    return memory.retrieve(job.batch.scope, args)


SPECS = {
    "search_imported_candidates": (JobInput, MarketContext, market_context),
    "get_prospect": (JobInput, ProspectView, get_prospect),
    "get_prospect_evidence": (EvidenceInput, Proofs, get_evidence),
    "find_duplicate_candidates": (JobInput, Receipt, duplicates),
    "request_company_research": (JobInput, Receipt, research_request),
    "propose_business_claim": (ClaimProposal, Receipt, claim_proposal),
    "propose_contact": (ContactCandidate, Receipt, contact_proposal),
    "calculate_qualification_score": (JobInput, ScoreView, score),
    "check_suppression": (JobInput, Receipt, suppression),
    "retrieve_commercial_memory": (memory.Query, memory.Hits, retrieve_memory),
}


def handler(name, function):
    async def execute(args, ctx):
        def scoped():
            job = bound_job(ctx)
            if (job.phase == "market") != (
                name in {"search_imported_candidates", "retrieve_commercial_memory"}
            ):
                raise Denied("crm_tool_denied")
            return function(args, job)

        return await sync_to_async(scoped)()

    return execute
