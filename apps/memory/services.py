"""Provenance is resolved in PostgreSQL. Tool input carries no scope or review authority."""

from typing import Literal
from uuid import UUID

from django.contrib.postgres.search import SearchQuery, SearchVector
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.db.models.fields.json import KeyTextTransform
from django.utils import timezone
from pydantic import Field

from apps.agents.registry import Schema
from apps.core.controls import Denied, digest, event, operator

from .models import KnowledgeSource, MemoryEvidence, MemoryRecord, MemorySeries

Category = Literal[
    "episodic", "organizational", "knowledge", "decision", "experiment", "procedure"
]
Kind = Literal[
    "fact", "observation", "hypothesis", "recommendation", "approved_decision"
]


class Content(Schema):
    text: str = Field(min_length=1, max_length=800)
    outcome: str = Field(default="", max_length=240)


class EvidenceRef(Schema):
    id: UUID
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Claim(Schema):
    key: str = Field(pattern=r"^[a-z0-9-]{1,80}$")
    category: Category
    kind: Kind
    content: Content
    evidence: list[EvidenceRef] = Field(min_length=1, max_length=4)


class Query(Schema):
    query: str = Field(default="", max_length=100)
    limit: int = Field(default=3, ge=1, le=5, strict=True)


class Hit(Schema):
    id: UUID
    revision: int
    category: Category
    kind: Kind
    verified: bool
    content: Content
    evidence: list[EvidenceRef]


class Hits(Schema):
    records: list[Hit]


class Proposed(Schema):
    accepted_for_review: bool


def reviewer(user, scope):
    return operator(user, "memory.verify_memory", synthetic=scope == "synthetic-demo")


@transaction.atomic
def register_source(user, scope, label, content, *, expires_at=None):
    actor = reviewer(user, scope)
    data = Content.model_validate(content).model_dump()
    source, created = KnowledgeSource.objects.get_or_create(
        scope=scope,
        label=label,
        content_hash=digest(data),
        defaults={"content": data, "registered_by": actor, "expires_at": expires_at},
    )
    if created:
        event(source, "source_registered", actor)
    return source


def resolve_sources(scope, refs, now):
    expected = {r.id: r.digest for r in refs}
    rows = list(
        KnowledgeSource.objects.select_for_update()
        .filter(scope=scope, pk__in=expected)
        .order_by("pk")
    )
    if len(rows) != len(refs) or any(
        s.invalidated_at
        or (s.expires_at and s.expires_at <= now)
        or expected[s.pk] != s.content_hash
        or digest(s.content) != s.content_hash
        for s in rows
    ):
        raise Denied("evidence_denied")
    return rows


@transaction.atomic
def check_evidence(scope, refs):
    resolve_sources(scope, refs, timezone.now())


@transaction.atomic
def write(
    scope,
    claim,
    *,
    task=None,
    invocation=None,
    user=None,
    verify=False,
    supersedes=None,
    expires_at=None,
    sensitivity="synthetic",
    valid_from=None,
):
    claim = Claim.model_validate(claim)
    now = timezone.now()
    actor = reviewer(user, scope) if user else "agent:proposal"
    if (
        not user
        and (
            not task
            or task.scope != scope
            or not invocation
            or sensitivity != "synthetic"
        )
    ) or (task and task.scope != scope):
        raise Denied("scope_denied")
    if (verify or supersedes or claim.kind == "approved_decision") and not (
        user and verify
    ):
        raise Denied("review_required")
    if sensitivity not in {"synthetic", "internal", "restricted"} or (
        expires_at and expires_at <= (valid_from or now)
    ):
        raise Denied("invalid_memory")
    sources = resolve_sources(scope, claim.evidence, now)
    data = claim.content.model_dump()
    if verify and claim.kind == "fact" and any(s.content != data for s in sources):
        raise Denied("conflicting_evidence")
    series, _ = MemorySeries.objects.get_or_create(scope=scope, key=claim.key)
    series = MemorySeries.objects.select_for_update().get(pk=series.pk)
    identity = digest(
        [
            claim.category,
            claim.kind,
            data,
            sorted([str(s.pk), s.content_hash] for s in sources),
            sensitivity,
            valid_from.isoformat() if valid_from else None,
            expires_at.isoformat() if expires_at else None,
        ]
    )
    existing = series.revisions.filter(
        content_hash=identity, verified=verify, retired_at=None
    ).first()
    if existing:
        return existing
    prior = series.revisions.filter(verified=True, retired_at=None).first()
    if verify and (prior.pk if prior else None) != supersedes:
        raise Denied("supersession_required")
    if verify and prior:
        prior.retired_at = now
        prior.save(update_fields=["retired_at", "modified_at"])
    latest = series.revisions.order_by("-revision").first()
    rec = MemoryRecord.objects.create(
        series=series,
        revision=latest.revision + 1 if latest else 1,
        category=claim.category,
        kind=claim.kind,
        content=data,
        content_hash=identity,
        verified=verify,
        actor=actor,
        task=task,
        invocation_id=invocation,
        supersedes=prior if verify else None,
        valid_from=valid_from or now,
        expires_at=expires_at,
        sensitivity=sensitivity,
    )
    MemoryEvidence.objects.bulk_create(
        [
            MemoryEvidence(record=rec, source=s, source_hash=s.content_hash)
            for s in sources
        ]
    )
    event(
        rec,
        "memory_verified" if verify else "memory_proposed",
        actor,
        revision=rec.revision,
    )
    return rec


@transaction.atomic
def invalidate(user, obj):
    if not isinstance(obj, (MemoryRecord, KnowledgeSource)):
        raise Denied("invalid_memory")
    obj = type(obj).objects.select_for_update().get(pk=obj.pk)
    actor = reviewer(
        user, obj.scope if isinstance(obj, KnowledgeSource) else obj.series.scope
    )
    field = "invalidated_at" if isinstance(obj, KnowledgeSource) else "retired_at"
    if not getattr(obj, field):
        setattr(obj, field, timezone.now())
        obj.save(
            update_fields=[field]
            if isinstance(obj, KnowledgeSource)
            else [field, "modified_at"]
        )
        event(obj, "memory_invalidated", actor)


def retrieve(scope, query, *, verified=False, category=None, kind=None):
    q = Query.model_validate(query)
    now = timezone.now()
    invalid = MemoryEvidence.objects.filter(record_id=OuterRef("pk")).filter(
        Q(source__invalidated_at__isnull=False)
        | Q(source__expires_at__lte=now)
        | ~Q(source_hash=F("source__content_hash"))
        | ~Q(source__scope=scope)
    )
    rows = (
        MemoryRecord.objects.filter(
            series__scope=scope,
            sensitivity="synthetic",
            retired_at=None,
            valid_from__lte=now,
        )
        .filter(Q(expires_at=None) | Q(expires_at__gt=now))
        .filter(
            ~Exists(invalid),
            Exists(MemoryEvidence.objects.filter(record_id=OuterRef("pk"))),
        )
    )
    if verified:
        rows = rows.filter(verified=True)
    if category:
        rows = rows.filter(category=category)
    if kind:
        rows = rows.filter(kind=kind)
    if q.query:
        rows = rows.annotate(
            document=SearchVector(
                KeyTextTransform("text", "content"),
                KeyTextTransform("outcome", "content"),
                config="simple",
            )
        ).filter(document=SearchQuery(q.query, config="simple"))
    hits = []
    for r in rows.prefetch_related("memoryevidence_set").order_by(
        "-verified", "-created_at", "id"
    )[: q.limit]:
        hit = Hit(
            id=r.pk,
            revision=r.revision,
            category=r.category,
            kind=r.kind,
            verified=r.verified,
            content=r.content,
            evidence=[
                EvidenceRef(id=e.source_id, digest=e.source_hash)
                for e in r.memoryevidence_set.all()
            ],
        )
        if len(Hits(records=[*hits, hit]).model_dump_json().encode()) > 3600:
            break
        hits.append(hit)
    return Hits(records=hits)
