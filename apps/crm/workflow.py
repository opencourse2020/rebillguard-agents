"""Commercial phases use the existing task lease, retries and transactional outbox."""

from collections import Counter
from datetime import timedelta
from html.parser import HTMLParser

from django.conf import settings
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from pydantic import Field

from apps.agents.limits import Fault
from apps.agents.models import AgentDefinition
from apps.agents.registry import Schema
from apps.core.controls import Denied, digest, event
from apps.finance import mandates
from apps.finance.models import CountAttempt, ProviderRequest
from apps.orchestration.models import State
from apps.orchestration.services import enqueue

from . import fixture, qualification
from .models import (
    Assessment,
    BatchCandidate,
    Lifecycle,
    Prospect,
    ResearchBatch,
    ResearchTask,
    Scope,
)
from .schemas import Claim
from .services import (
    ingest,
    lock,
    permission,
    record_contact,
    record_evidence,
    source,
    transition,
)


class Objective(Schema):
    key: str = Field(pattern=r"^[a-z0-9-]{1,60}$")
    objective: str = Field(min_length=1, max_length=240)
    market: str = Field(min_length=1, max_length=100)
    max_candidates: int = Field(default=30, ge=1, le=50, strict=True)


def queue(batch, phase, prospect=None):
    from apps.agents.roles import COMMERCIAL

    role = COMMERCIAL[(batch.scope, phase)]
    definition, _ = AgentDefinition.objects.get_or_create(
        role=role.key, prompt_version=role.prompt.version, defaults=role.db_defaults()
    )
    data = {
        "batch_id": str(batch.pk),
        "prospect_id": str(prospect.pk) if prospect else None,
        "phase": phase,
        "complexity": "standard" if phase in {"market", "verify"} else "routine",
        "evidence_refs": (
            [
                str(pk)
                for pk in prospect.evidence.order_by("-observed_at", "pk").values_list(
                    "pk", flat=True
                )[:20]
            ]
            if prospect
            else []
        ),
    }
    key = f"{batch.pk}:{prospect.pk if prospect else 'market'}"
    if batch.mandate_id:
        task = mandates.assign(batch.mandate, definition, key, data)
    else:
        task = enqueue(definition, key, data)
    job, _ = ResearchTask.objects.get_or_create(
        batch=batch, prospect=prospect, phase=phase, defaults={"task": task}
    )
    return job


@transaction.atomic
def schedule(user, scope, config, category, reference, discovery, *, mandate=None):
    actor = permission(user, scope, "operate_research")
    options = Objective.model_validate(config)
    if mandate and (
        mandate.policy.scope != scope
        or mandate.account.synthetic != (scope == Scope.SYNTHETIC)
    ):
        raise Denied("mandate_scope_denied")
    lock(scope)
    records = ingest(user, scope, category, reference, discovery)
    if len(records) > options.max_candidates:
        raise Denied("batch_candidate_limit")
    checksum = digest(
        [
            options.model_dump(),
            [str(record.pk) for record in records],
            str(mandate.pk) if mandate else None,
        ]
    )
    batch, created = ResearchBatch.objects.get_or_create(
        scope=scope,
        key=options.key,
        defaults={
            "objective": options.objective,
            "market": options.market,
            "approved_by": actor,
            "constraints": {
                "max_candidates": options.max_candidates,
                "website_pages": 3,
            },
            "input_digest": checksum,
            "mandate": mandate,
        },
    )
    if batch.input_digest != checksum:
        raise Denied("batch_conflict")
    if not created:
        return batch
    BatchCandidate.objects.bulk_create(
        [
            BatchCandidate(batch=batch, record=r)
            for r in {r.pk: r for r in records}.values()
        ]
    )
    queue(batch, "market")
    prospects = Prospect.objects.filter(
        pk__in={r.prospect_id for r in records} - {None}, scope=scope
    ).order_by("pk")
    for prospect in prospects.exclude(status=Lifecycle.ARCHIVED):
        if prospect.status == Lifecycle.DISCOVERED:
            transition(prospect, Lifecycle.PENDING, "research_queued", actor)
        queue(batch, "research", prospect)
    event(batch, "crm_batch_queued", actor, candidates=len(records))
    return batch


def job_for(task):
    job = (
        ResearchTask.objects.select_related("batch", "prospect")
        .filter(task=task)
        .first()
    )
    data = task.payload
    if (
        not job
        or job.batch.scope != task.scope
        or (
            str(job.batch_id),
            str(job.prospect_id) if job.prospect_id else None,
            job.phase,
        )
        != (data.get("batch_id"), data.get("prospect_id"), data.get("phase"))
    ):
        raise Denied("crm_job_denied")
    if job.prospect and job.prospect.scope != task.scope:
        raise Denied("crm_scope_denied")
    return job


class FixturePage(HTMLParser):
    """Extract only designated fixture claims and explicitly published addresses."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.claims = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        key = (attrs.get("name") or "").removeprefix("raos:")
        if (
            tag == "meta"
            and (attrs.get("name") or "").startswith("raos:")
            and key in {"identity", "country", *fixture.CLAIMS} - {"contact"}
        ):
            self.claims.append((key, attrs.get("content")))
        url = attrs.get("href") or ""
        if tag == "a" and url.startswith("mailto:") and "?" not in url:
            self.claims.append(("contact", url.removeprefix("mailto:")))


def collect_fixture(job, actor):
    prospect = job.prospect
    page = fixture.fixture_page(prospect)
    if not page:
        return
    url, markup = page
    parser = FixturePage()
    parser.feed(markup.decode("utf-8"))
    src = source(job.batch.scope, "fixture_page", url)
    old = prospect.domain.startswith("kelp.")
    observed = (
        job.batch.created_at - timedelta(days=100) if old else job.batch.created_at
    )
    for kind, value in parser.claims:
        proof = record_evidence(
            prospect,
            src,
            Claim(kind=kind, value=value, state="verified"),
            actor=actor,
            observed=observed,
            expires=observed + timedelta(days=90),
            research=job,
        )
        if kind == "contact" and proof.expires_at > timezone.now():
            record_contact(prospect, {"address": value, "evidence_id": proof.pk})


def commit_result(task, role, output):
    """Called within the worker's fenced finish transaction."""
    job = job_for(task)
    lock(task.scope)
    actor = "service:" + role.key
    if job.phase == "market":
        if output.result.batch_cap > job.batch.constraints["max_candidates"]:
            raise Denied("unapproved_batch_size")
        event(job, "crm_market_recommendation", actor, batch=str(job.batch_id))
        return
    prospect = Prospect.objects.get(pk=job.prospect_id, scope=task.scope)
    job.prospect = prospect
    if prospect.status == Lifecycle.ARCHIVED:
        return
    if job.phase == "research":
        if task.scope == Scope.SYNTHETIC:
            collect_fixture(job, actor)
        if prospect.status in {Lifecycle.DISCOVERED, Lifecycle.PENDING}:
            transition(prospect, Lifecycle.RESEARCHED, "research_completed", actor)
        queue(job.batch, "qualify", prospect)
    elif job.phase == "qualify":
        data, _ = qualification.snapshot(prospect)
        if output.result.score != data["score"]:
            raise Denied("qualification_score_mismatch")
        qualification.assess(prospect, research=job, actor=actor)
        queue(job.batch, "verify", prospect)
    else:
        assessment = Assessment.objects.filter(
            research__batch=job.batch, research__phase="qualify", prospect=prospect
        ).latest("created_at")
        qualification.independent_review(
            prospect,
            assessment,
            actor=actor,
            research=job,
            recommendation=output.result.verdict,
        )


def provider_for(task, root_id):
    from apps.agents.eligibility import eligible
    from apps.agents.governed_provider import GovernedProvider
    from apps.finance.models import MandateTask
    from apps.finance.services import Binding

    from .provider import CommercialFakeProvider, respond

    try:
        workflow = eligible(task)
    except Denied:
        raise Fault("policy_blocked") from None
    synthetic = workflow.classification == "synthetic"
    assignment = (
        MandateTask.objects.select_related("mandate__account").filter(task=task).first()
    )
    if not assignment:
        return CommercialFakeProvider()
    if assignment.mandate.account.synthetic != synthetic or (
        not synthetic and not settings.RAOS_COMMERCIAL_LIVE
    ):
        raise Fault("policy_blocked")
    return GovernedProvider(
        Binding(
            task.pk,
            task.attempts,
            root_id,
            task.lease_token,
            synthetic=synthetic,
            standing=True,
        ),
        fixture=respond if synthetic else None,
    )


def status(batch):
    records = batch.candidates.select_related("record")
    outcomes = Counter(x.record.outcome for x in records)
    jobs = list(batch.jobs.select_related("task", "prospect"))
    research = [j for j in jobs if j.phase == "research"]
    prospects = [j.prospect for j in research]
    priorities = Counter(p.priority for p in prospects if qualification.ready(p))
    states = Counter(p.status for p in prospects)
    terminal = {State.SUCCEEDED, State.FAILED, State.BLOCKED}
    complete = bool(jobs) and all(j.task.state in terminal for j in jobs)
    mock_count = CountAttempt.objects.filter(
        task__crm_job__batch=batch, tokencountevidence__isnull=False
    )
    requests = ProviderRequest.objects.filter(task__crm_job__batch=batch)
    estimated = requests.filter(provider="openai_mock", state="estimated")
    return {
        "batch": str(batch.pk),
        "complete": complete,
        "imported": sum(outcomes.values()),
        "duplicates": outcomes["duplicate"],
        "identity_conflicts": outcomes["conflict"],
        "research_completed": sum(j.task.state == State.SUCCEEDED for j in research),
        "priority_a": priorities["A"],
        "priority_b": priorities["B"],
        "blocked": sum(
            states[state]
            for state in (
                Lifecycle.REJECTED,
                Lifecycle.REVIEW,
                Lifecycle.CONTACTED,
                Lifecycle.SUPPRESSED,
            )
        ),
        "previously_contacted": states[Lifecycle.CONTACTED],
        "suppressed": states[Lifecycle.SUPPRESSED],
        "missing_evidence": sum(p.completeness < 7 for p in prospects),
        "failed_jobs": sum(j.task.state in {State.FAILED, State.BLOCKED} for j in jobs),
        "attempts": max((j.task.attempts for j in jobs), default=0),
        "mock_counts": mock_count.count(),
        "mock_settled": estimated.count(),
        "synthetic_estimate_usd": str(
            estimated.aggregate(total=Sum("cost"))["total"] or 0
        ),
        "real_model_requests": requests.filter(provider="openai").count(),
        "real_research_requests": 0,
        "actual_spend_usd": "0.00",
        "scores": {p.domain: {"score": p.score, "state": p.status} for p in prospects},
    }
