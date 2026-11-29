"""Trusted CRM write boundary, serialized per scope for identity and eligibility decisions."""

from datetime import timedelta
from urllib.parse import urlsplit

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.controls import Denied, digest, event, operator

from .models import (
    BusinessContact,
    CandidateRecord,
    Evidence,
    HistoricalContact,
    Identifier,
    Lifecycle,
    ProofState,
    Prospect,
    Scope,
    Source,
    StatusEvent,
    Suppression,
)
from .schemas import (
    Candidate,
    Claim,
    ContactCandidate,
    History,
    domain_name,
    mailbox,
    normalized,
)

CATEGORIES = {
    "fixture",
    "fixture_page",
    "csv",
    "fmcsa",
    "approved_seed",
    "company_page",
    "official",
    "history",
}
VERIFICATION_SOURCES = {"fixture_page", "company_page", "official"}
MAX_EVIDENCE = 200
OFFICIAL_HOSTS = {
    "www.fmcsa.dot.gov",
    "fmcsa.dot.gov",
    "li-public.fmcsa.dot.gov",
    "data.transportation.gov",
    "safer.fmcsa.dot.gov",
}


def permission(user, scope, perm):
    if scope not in Scope.values:
        raise Denied("crm_scope_denied")
    return operator(user, f"crm.{perm}")


def lock(scope):
    if scope not in Scope.values:
        raise Denied("crm_scope_denied")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_advisory_xact_lock(%s, %s)", [41001, Scope.values.index(scope)]
        )


def source(scope, category, reference):
    if category not in CATEGORIES or not reference or len(reference) > 480:
        raise Denied("source_required")
    if (category.startswith("fixture") and scope != Scope.SYNTHETIC) or (
        category in {"company_page", "official"} and scope != Scope.PUBLIC
    ):
        raise Denied("source_scope_denied")
    if category in VERIFICATION_SOURCES:
        try:
            url = urlsplit(reference)
            if (
                url.scheme != "https"
                or not domain_name(url.hostname)
                or url.username
                or url.password
                or url.port not in (None, 443)
                or url.fragment
                or url.query
                or (category == "official" and url.hostname not in OFFICIAL_HOSTS)
                or (scope == Scope.SYNTHETIC) != url.hostname.endswith(".invalid")
            ):
                raise ValueError()
        except ValueError:
            raise Denied("source_url_denied") from None
    elif not reference.startswith(("import:", "fixture:")):
        raise Denied("source_reference_denied")
    row, _ = Source.objects.get_or_create(
        scope=scope,
        category=category,
        reference=reference,
        defaults={
            "rights": "synthetic" if category.startswith("fixture") else "facts_only"
        },
    )
    return row


def transition(prospect, target, reason, actor):
    previous = prospect.status
    if target == previous:
        return
    if (
        previous == Lifecycle.ARCHIVED
        or (
            target == Lifecycle.READY
            and (previous != Lifecycle.QUALIFIED or reason != "independent_verified")
        )
        or (
            target == Lifecycle.QUALIFIED
            and previous not in {Lifecycle.RESEARCHED, Lifecycle.REVIEW}
        )
        or (
            target == Lifecycle.RESEARCHED
            and previous
            not in {Lifecycle.PENDING, Lifecycle.DISCOVERED, Lifecycle.REVIEW}
        )
        or (
            target == Lifecycle.PENDING
            and previous in {Lifecycle.SUPPRESSED, Lifecycle.CONTACTED}
        )
    ):
        raise Denied("crm_transition_denied")
    prospect.status = target
    prospect.save(update_fields=["status"])
    StatusEvent.objects.create(
        prospect=prospect, previous=previous, current=target, reason=reason, actor=actor
    )


def identity_keys(candidate):
    return {
        k: v
        for k, v in {
            "domain": candidate.domain,
            "usdot": candidate.usdot,
            "docket": candidate.docket,
        }.items()
        if v
    }


def duplicate_candidates(scope, candidate):
    keys = identity_keys(candidate)
    names = {normalized(candidate.legal_name), normalized(candidate.trading_name)} - {
        ""
    }
    identity = Q(pk__in=[])
    for kind, value in keys.items():
        identity |= Q(identifiers__kind=kind, identifiers__value=value)
    strong = Prospect.objects.filter(identity, scope=scope).distinct()
    aliases = CandidateRecord.objects.filter(
        source__scope=scope, aliases__overlap=list(names), prospect__isnull=False
    )
    weak = Q(normalized_name__in=names) | Q(pk__in=aliases.values("prospect_id"))
    if candidate.contact_hint:
        weak |= Q(contacts__address=candidate.contact_hint)
    return list(strong.order_by("pk")[:21]), list(
        Prospect.objects.filter(weak, scope=scope).distinct().order_by("pk")[:21]
    )


def import_record(src, candidate, actor):
    body = candidate.model_dump(mode="json")
    checksum = digest(body)
    existing = CandidateRecord.objects.filter(source=src, key=candidate.key).first()
    if existing:
        if existing.digest != checksum:
            raise Denied("candidate_revision_required")
        return existing
    aliases = sorted(
        {normalized(candidate.legal_name), normalized(candidate.trading_name)} - {""}
    )
    strong, weak = duplicate_candidates(src.scope, candidate)
    known = {p.pk: p for p in strong + weak}
    keys = identity_keys(candidate)
    matched = strong[0] if len(strong) == 1 and len(known) == 1 else None
    if matched:
        ids = dict(
            matched.identifiers.exclude(kind="alias").values_list("kind", "value")
        )
        names = {matched.normalized_name, normalized(matched.trading_name)} - {""}
        aliases_match = CandidateRecord.objects.filter(
            prospect=matched, aliases__overlap=aliases
        ).exists()
        same_name = bool(
            names
            & {normalized(candidate.legal_name), normalized(candidate.trading_name)}
        )
        if not (same_name or aliases_match) or any(
            k in ids and ids[k] != v for k, v in keys.items()
        ):
            matched = None
    if matched:
        prospect, outcome = matched, "duplicate"
    elif known:
        record = CandidateRecord.objects.create(
            source=src,
            key=candidate.key,
            payload=body,
            aliases=aliases,
            digest=checksum,
            outcome="conflict",
        )
        record.matches.set(known.values())
        for item in known.values():
            item.identity_conflict = True
            item.save(update_fields=["identity_conflict"])
            if item.status not in {
                Lifecycle.ARCHIVED,
                Lifecycle.SUPPRESSED,
                Lifecycle.CONTACTED,
            }:
                transition(item, Lifecycle.REVIEW, "identity_conflict", actor)
        event(record, "crm_identity_conflict", actor)
        return record
    else:
        prospect = Prospect.objects.create(
            scope=src.scope,
            legal_name=candidate.legal_name,
            trading_name=candidate.trading_name,
            normalized_name=normalized(candidate.legal_name),
            domain=candidate.domain,
            country=candidate.country,
            region=candidate.region,
            city=candidate.city,
        )
        StatusEvent.objects.create(
            prospect=prospect,
            current=Lifecycle.DISCOVERED,
            reason="candidate_imported",
            actor=actor,
        )
        outcome = "created"
    for kind, value in keys.items():
        Identifier.objects.get_or_create(
            scope=src.scope, kind=kind, value=value, defaults={"prospect": prospect}
        )
    # A shared alias is never a strong identifier.
    record = CandidateRecord.objects.create(
        source=src,
        key=candidate.key,
        payload=body,
        aliases=aliases,
        digest=checksum,
        prospect=prospect,
        outcome=outcome,
    )
    if src.category == "fmcsa" and candidate.authority_raw:
        record_evidence(
            prospect,
            src,
            {
                "kind": "operating",
                "state": "unknown" if candidate.authority == "unknown" else "observed",
                "value": candidate.authority,
            },
            actor=actor,
            observed=record.created_at,
            expires=record.created_at + timedelta(days=90),
        )
    return record


@transaction.atomic
def ingest(user, scope, category, reference, discovery):
    actor = permission(user, scope, "operate_research")
    if category not in {"fixture", "csv", "fmcsa", "approved_seed"}:
        raise Denied("candidate_source_denied")
    if category == "fixture" and scope != Scope.SYNTHETIC:
        raise Denied("source_scope_denied")
    lock(scope)
    src = source(scope, category, reference)
    found = []
    for index, item in enumerate(discovery.candidates()):
        if index >= 1000:
            raise Denied("discovery_limit")
        candidate = Candidate.model_validate(item)
        if candidate.domain and (scope == Scope.SYNTHETIC) != candidate.domain.endswith(
            ".invalid"
        ):
            raise Denied("candidate_scope_denied")
        if candidate.contact_hint and (
            scope == Scope.SYNTHETIC
        ) != candidate.contact_hint.endswith(".invalid"):
            raise Denied("candidate_scope_denied")
        found.append(import_record(src, candidate, actor))
    if not found:
        raise Denied("discovery_empty")
    return found


@transaction.atomic
def dismiss_duplicate(user, scope, record_id):
    actor = permission(user, scope, "verify_prospect")
    lock(scope)
    record = CandidateRecord.objects.get(
        pk=record_id, source__scope=scope, outcome="conflict"
    )
    if record.resolved_at:
        return
    record.resolved_at = timezone.now()
    record.save(update_fields=["resolved_at"])
    for p in record.matches.all():
        p.identity_conflict = p.candidate_conflicts.filter(resolved_at=None).exists()
        p.save(update_fields=["identity_conflict"])
    event(record, "crm_candidate_conflict_dismissed", actor)


def record_evidence(prospect, src, claim, *, actor, observed, expires, research=None):
    claim = Claim.model_validate(claim)
    if (
        src.scope != prospect.scope
        or (
            research
            and (
                research.prospect_id != prospect.pk
                or research.batch.scope != prospect.scope
            )
        )
        or observed > timezone.now()
        or expires <= observed
        or (claim.published_on and claim.published_on > observed.date())
        or (claim.excerpt and src.rights != "synthetic")
        or (
            claim.state == ProofState.VERIFIED
            and src.category not in VERIFICATION_SOURCES
        )
    ):
        raise Denied("provenance_denied")
    if (
        src.category in {"company_page", "fixture_page"}
        and domain_name(urlsplit(src.reference).hostname) != prospect.domain
    ):
        raise Denied("source_domain_denied")
    if (
        claim.kind == "identity"
        and claim.state == ProofState.VERIFIED
        and normalized(claim.value)
        not in {prospect.normalized_name, normalized(prospect.trading_name)}
    ):
        raise Denied("identity_proof_denied")
    if claim.kind == "contact" and (
        prospect.scope == Scope.SYNTHETIC
    ) != claim.value.endswith(".invalid"):
        raise Denied("contact_scope_denied")
    identity = digest(
        [
            str(src.pk),
            claim.model_dump(mode="json"),
            observed.isoformat(),
            expires.isoformat(),
        ]
    )
    known = prospect.evidence.filter(content_digest=identity).first()
    if known:
        return known
    if prospect.evidence.count() >= MAX_EVIDENCE:
        raise Denied("evidence_limit")
    proof = Evidence.objects.create(
        prospect=prospect,
        source=src,
        claim=claim.kind,
        value=claim.value,
        state=claim.state,
        observed_at=observed,
        expires_at=expires,
        excerpt=claim.excerpt,
        published_on=claim.published_on,
        content_digest=identity,
        sensitivity=(
            "synthetic"
            if prospect.scope == Scope.SYNTHETIC
            else "approved_public_business"
        ),
        research=research,
        recorded_by=actor,
    )
    if prospect.status == Lifecycle.READY:
        transition(prospect, Lifecycle.REVIEW, "evidence_changed", actor)
    return proof


def record_contact(prospect, proposal):
    proposal = ContactCandidate.model_validate(proposal)
    proof = prospect.evidence.filter(
        pk=proposal.evidence_id,
        source__scope=prospect.scope,
        claim="contact",
        state=ProofState.VERIFIED,
        value=proposal.address,
        expires_at__gt=timezone.now(),
        source__category__in={"company_page", "fixture_page"},
    ).first()
    if not proof:
        raise Denied("published_contact_required")
    local = proposal.address.split("@")[0].split("+")[0]
    channel = (
        "role"
        if local
        in {
            "info",
            "sales",
            "contact",
            "operations",
            "support",
            "quotes",
            "freight",
            "ltl",
            "dispatch",
        }
        else "published"
    )
    row, _ = BusinessContact.objects.update_or_create(
        prospect=prospect,
        address=proposal.address,
        defaults={
            "proof": proof,
            "department": proposal.department,
            "channel": channel,
        },
    )
    return row


@transaction.atomic
def verify_evidence(
    user,
    scope,
    prospect_id,
    category,
    reference,
    claim,
    *,
    observed_at,
    expires_at=None,
):
    actor = permission(user, scope, "verify_prospect")
    lock(scope)
    prospect = Prospect.objects.get(scope=scope, pk=prospect_id)
    proof = record_evidence(
        prospect,
        source(scope, category, reference),
        claim,
        actor=actor,
        observed=observed_at,
        expires=expires_at or observed_at + timedelta(days=90),
    )
    if (
        proof.claim == "contact"
        and proof.state == ProofState.VERIFIED
        and proof.expires_at > timezone.now()
    ):
        record_contact(prospect, {"address": proof.value, "evidence_id": proof.pk})
    return proof


def history_for(prospect, address_list):
    match = Q(prospect=prospect)
    if prospect.domain:
        match |= Q(domain=prospect.domain)
    if address_list:
        match |= Q(address__in=address_list)
    match |= Q(normalized_company=prospect.normalized_name)
    return HistoricalContact.objects.filter(match, scope=prospect.scope).exists()


def suppressions_for(prospect, addresses):
    match = Q(kind="prospect", target=str(prospect.pk))
    if prospect.domain:
        match |= Q(kind="domain", target=prospect.domain)
    if addresses:
        match |= Q(kind="address", target__in=addresses)
    return Suppression.objects.filter(match, scope=prospect.scope)


def apply_suppression(scope, kind, target, reason, actor, history=None):
    if reason not in {"opt_out", "hard_bounce", "operator"}:
        raise Denied("invalid_suppression")
    if kind == "address":
        target = mailbox(target)
        prospects = Prospect.objects.filter(scope=scope, contacts__address=target)
    elif kind == "domain":
        target = domain_name(target)
        prospects = Prospect.objects.filter(scope=scope, domain=target)
    elif kind == "prospect":
        prospects = Prospect.objects.filter(scope=scope, pk=target)
        if not prospects.exists():
            raise Denied("prospect_scope_denied")
    else:
        raise Denied("invalid_suppression")
    if not target or (
        kind != "prospect" and (scope == Scope.SYNTHETIC) != target.endswith(".invalid")
    ):
        raise Denied("invalid_suppression")
    row, created = Suppression.objects.get_or_create(
        scope=scope,
        kind=kind,
        target=target,
        reason=reason,
        defaults={"actor": actor, "history": history},
    )
    if created:
        event(row, "crm_suppression_recorded", actor)
    for prospect in prospects.exclude(status=Lifecycle.ARCHIVED):
        transition(prospect, Lifecycle.SUPPRESSED, reason, actor)
    if kind == "address" and reason == "hard_bounce":
        BusinessContact.objects.filter(prospect__scope=scope, address=target).update(
            delivery="hard_bounce"
        )
    return row


@transaction.atomic
def suppress(user, scope, kind, target, reason="operator"):
    actor = permission(user, scope, "manage_suppression")
    lock(scope)
    return apply_suppression(scope, kind, target, reason, actor)


@transaction.atomic
def ingest_history(user, scope, reference, entries):
    actor = permission(user, scope, "import_history")
    lock(scope)
    src = source(scope, "history", reference)
    count = 0
    for index, raw in enumerate(entries):
        if index >= 1000:
            raise Denied("history_limit")
        row = History.model_validate(raw)
        if any(
            (scope == Scope.SYNTHETIC) != value.endswith(".invalid")
            for value in (row.address, row.domain)
            if value
        ):
            raise Denied("history_scope_denied")
        match = Q(pk__in=[])
        if row.domain:
            match |= Q(domain=row.domain) | Q(
                identifiers__kind="domain", identifiers__value=row.domain
            )
        if row.address:
            match |= Q(contacts__address=row.address)
        if row.company:
            match |= Q(normalized_name=normalized(row.company))
        prospects = list(Prospect.objects.filter(match, scope=scope).distinct())
        ident = digest(row.model_dump(mode="json"))
        if row.external_reference:
            prior = HistoricalContact.objects.filter(
                scope=scope,
                external_reference=row.external_reference,
                address=row.address,
                medium=row.medium,
                digest=ident,
            ).first()
            if prior:
                continue
        item, created = HistoricalContact.objects.get_or_create(
            source=src,
            digest=ident,
            defaults={
                **row.model_dump(),
                "normalized_company": normalized(row.company),
                "scope": scope,
                "prospect": prospects[0] if len(prospects) == 1 else None,
            },
        )
        if not created:
            continue
        count += 1
        for reason, applies in (
            ("opt_out", row.opt_out),
            ("hard_bounce", row.delivery == "hard_bounce"),
        ):
            if applies:
                apply_suppression(
                    scope,
                    "address" if row.address else "domain",
                    row.address or row.domain,
                    reason,
                    actor,
                    item,
                )
        for prospect in prospects:
            prospect.refresh_from_db(fields=["status"])
            if prospect.status not in {Lifecycle.ARCHIVED, Lifecycle.SUPPRESSED}:
                transition(prospect, Lifecycle.CONTACTED, "historical_contact", actor)
        event(item, "crm_contact_history_imported", actor)
    return count
