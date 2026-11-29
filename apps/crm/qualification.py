"""Deterministic scoring and independent application-level promotion."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from apps.core.controls import Denied, digest, event

from .models import Assessment, Lifecycle, ProofState, Prospect, Verification
from .services import history_for, lock, permission, suppressions_for, transition

VERSION = "p41-v1"
WEIGHTS = {
    "ltl": {"explicit": 30, "limited": 15},
    "brokerage": {"broker": 20, "3pl": 20, "related": 10},
    "size": {"small": 15, "estimated_small": 7},
    "contact": {"role": 15, "published": 10},
    "rebill": {"explicit": 15, "accessorial": 8},
    "operating": {"active": 5},
}


def snapshot(prospect, now=None):
    now = now or timezone.now()
    current = list(
        prospect.evidence.filter(
            source__scope=prospect.scope,
            expires_at__gt=now,
            observed_at__gte=now - timedelta(days=90),
            state__in=[ProofState.VERIFIED, ProofState.CONTRADICTED],
        ).order_by("pk")
    )
    grouped = {}
    for proof in current:
        if proof.state == ProofState.VERIFIED:
            grouped.setdefault(proof.claim, set()).add(proof.value)
    substantive = {"identity", "ltl", "brokerage", "operating", "contact"}
    contradictory = any(
        p.state == ProofState.CONTRADICTED and p.claim in substantive for p in current
    )
    incompatible = {
        "ltl": {"absent", "explicit", "limited"},
        "brokerage": {"absent", "broker", "3pl"},
        "operating": {"active", "inactive", "pending", "not_applicable"},
    }
    contradictory |= any(
        len(grouped.get(k, set()) & values) > 1
        and (k == "operating" or "absent" in grouped[k])
        for k, values in incompatible.items()
    )
    contacts = list(prospect.contacts.order_by("channel", "address"))
    ids = {
        p.pk for p in current if p.state == ProofState.VERIFIED and p.claim == "contact"
    }
    available = [
        c for c in contacts if c.proof_id in ids and c.delivery != "hard_bounce"
    ]
    addresses = [c.address for c in contacts]
    suppressed = suppressions_for(prospect, addresses).exists()
    contacted = history_for(prospect, addresses)
    grouped["contact"] = {c.channel for c in available}
    components = {
        kind: max((weights.get(value, 0) for value in grouped.get(kind, ())), default=0)
        for kind, weights in WEIGHTS.items()
    }
    score = sum(components.values())
    blockers = []
    for reason, blocked in (
        ("suppressed", suppressed),
        ("previously_contacted", contacted),
        ("identity_conflict", prospect.identity_conflict),
        ("contradicted", contradictory),
        ("inactive_authority", "inactive" in grouped.get("operating", ())),
        ("identity_missing", not grouped.get("identity")),
        ("market_unverified", grouped.get("country") != {"US"}),
        ("ltl_missing", "explicit" not in grouped.get("ltl", ())),
        (
            "brokerage_missing",
            not ({"broker", "3pl"} & grouped.get("brokerage", set())),
        ),
        ("contact_missing", not available),
        ("operating_unverified", "active" not in grouped.get("operating", ())),
        ("below_threshold", score < 55),
    ):
        if blocked:
            blockers.append(reason)
    evidence_ids = [str(p.pk) for p in current]
    facts = {
        kind: sorted(values) for kind, values in grouped.items() if kind != "contact"
    }
    return {
        "policy_version": VERSION,
        "score": score,
        "priority": "A" if score >= 75 else "B" if score >= 55 else "C",
        "components": components,
        "evidence_ids": evidence_ids,
        "blockers": blockers,
    }, facts


def assess(prospect, *, research=None, actor):
    data, facts = snapshot(prospect)
    assessment, _ = Assessment.objects.get_or_create(
        prospect=prospect,
        research=research,
        input_digest=digest(data),
        defaults={**data, "assessed_by": actor},
    )
    prospect.score = assessment.score
    prospect.priority = assessment.priority
    prospect.qualification_version = VERSION
    prospect.facts = facts
    prospect.completeness = sum(
        bool(facts.get(x)) if x != "contact" else bool(data["components"]["contact"])
        for x in ("identity", *WEIGHTS)
    )
    prospect.save(
        update_fields=[
            "score",
            "priority",
            "qualification_version",
            "completeness",
            "facts",
        ]
    )
    if prospect.status in {Lifecycle.ARCHIVED, Lifecycle.SUPPRESSED}:
        return assessment
    if prospect.status == Lifecycle.CONTACTED:
        if "suppressed" in assessment.blockers:
            transition(
                prospect, Lifecycle.SUPPRESSED, "deterministic_assessment", actor
            )
        return assessment
    if prospect.status == Lifecycle.READY:
        if ready(prospect):
            return assessment
        transition(prospect, Lifecycle.REVIEW, "reassessment", actor)
    if prospect.status in {Lifecycle.DISCOVERED, Lifecycle.PENDING, Lifecycle.REVIEW}:
        transition(prospect, Lifecycle.RESEARCHED, "evidence_reviewed", actor)
    blockers = set(assessment.blockers)
    if not blockers and prospect.status == Lifecycle.REJECTED:
        transition(prospect, Lifecycle.REVIEW, "reassessment", actor)
    if "suppressed" in blockers:
        state = Lifecycle.SUPPRESSED
    elif "previously_contacted" in blockers:
        state = Lifecycle.CONTACTED
    elif blockers & {"identity_conflict", "contradicted", "inactive_authority"}:
        state = Lifecycle.REVIEW
    elif blockers:
        state = (
            Lifecycle.REJECTED
            if "absent" in facts.get("ltl", ())
            or "absent" in facts.get("brokerage", ())
            or (
                blockers & {"ltl_missing", "brokerage_missing"}
                and not blockers & {"identity_missing", "contact_missing"}
            )
            else Lifecycle.REVIEW
        )
    else:
        state = Lifecycle.QUALIFIED
    transition(prospect, state, "deterministic_assessment", actor)
    return assessment


def independent_review(
    prospect, assessment, *, actor, research=None, recommendation="verified"
):
    data, _ = snapshot(prospect)
    reasons = data["blockers"]
    if assessment.prospect_id != prospect.pk or digest(data) != assessment.input_digest:
        verdict, reasons = "conflict_detected", ["assessment_snapshot_changed"]
    elif research and (
        research.phase != "verify"
        or research.prospect_id != prospect.pk
        or not assessment.research
        or research.batch_id != assessment.research.batch_id
        or assessment.research.phase != "qualify"
    ):
        verdict, reasons = "conflict_detected", ["independent_review_required"]
    elif set(reasons) & {"identity_conflict", "contradicted", "inactive_authority"}:
        verdict = "conflict_detected"
    elif set(reasons) & {"suppressed", "previously_contacted"}:
        verdict = "rejected"
    elif reasons:
        verdict = "more_research_required"
    else:
        verdict = recommendation
    row, _ = Verification.objects.get_or_create(
        assessment=assessment,
        actor=actor,
        verdict=verdict,
        defaults={"research": research, "reasons": reasons},
    )
    if verdict == "verified" and prospect.status == Lifecycle.QUALIFIED:
        transition(prospect, Lifecycle.READY, "independent_verified", actor)
        prospect.last_verified_at = timezone.now()
        prospect.save(update_fields=["last_verified_at"])
    elif verdict != "verified" and prospect.status in {
        Lifecycle.READY,
        Lifecycle.QUALIFIED,
    }:
        transition(prospect, Lifecycle.REVIEW, "verification_blocked", actor)
    event(row, "crm_independent_review", actor)
    return row


def ready(prospect):
    if prospect.status != Lifecycle.READY:
        return False
    data, _ = snapshot(prospect)
    return (
        not data["blockers"]
        and Verification.objects.filter(
            assessment__prospect=prospect,
            assessment__input_digest=digest(data),
            verdict="verified",
        ).exists()
    )


@transaction.atomic
def operator_assess(user, scope, prospect_id):
    actor = permission(user, scope, "operate_research")
    lock(scope)
    prospect = Prospect.objects.get(pk=prospect_id, scope=scope)
    assessment = assess(prospect, actor=actor)
    event(assessment, "crm_operator_assessment", actor)
    return assessment


@transaction.atomic
def operator_review(user, scope, assessment_id, recommendation="verified"):
    if recommendation not in {
        "verified",
        "more_research_required",
        "conflict_detected",
        "rejected",
    }:
        raise Denied("invalid_verdict")
    actor = permission(user, scope, "verify_prospect")
    lock(scope)
    assessment = Assessment.objects.select_related("prospect").get(
        pk=assessment_id, prospect__scope=scope
    )
    if assessment.research or not assessment.prospect.status == Lifecycle.QUALIFIED:
        raise Denied("independent_review_required")
    if assessment.assessed_by == actor:
        raise Denied("independent_review_required")
    return independent_review(
        assessment.prospect, assessment, actor=actor, recommendation=recommendation
    )
