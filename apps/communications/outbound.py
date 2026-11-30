"""Exact-content governance and the durable handoff to the mailbox provider."""

from datetime import UTC, timedelta
from uuid import uuid4

from django.db import connection, transaction
from django.utils import timezone

from apps.agents.models import AgentDefinition
from apps.core.controls import Denied, digest, event, operator
from apps.crm.models import ProofState, Scope
from apps.crm.services import lock
from apps.governance import services as governance
from apps.governance.models import ActionProposal
from apps.orchestration.models import AgentTask, State

from .models import (
    CommunicationMessage,
    CommunicationThread,
    DeliveryEvent,
    FollowUpTask,
    MessageDraft,
    MessageReview,
    OutboundExecution,
    Purpose,
)
from .policy import current_policy, eligible
from .providers import RFC, TOKEN, Wire, check_identity, header, provider_for

INTAKE = "https://rebillguard.com/check-my-rebill/"
PRODUCT = (
    "RebillGuard reviews LTL rebills and prepares evidence-backed dispute responses."
)
PRICE = "Your first completed review is free. Each subsequent completed review costs USD 99. There is no subscription or guaranteed recovery."


def personalization(contact, purpose, refs=None):
    if not contact or purpose != Purpose.OFFER:
        return [], []
    proof = contact.prospect.evidence.filter(
        claim="ltl",
        value="explicit",
        state=ProofState.VERIFIED,
        source__scope=contact.prospect.scope,
        source__category__in=["company_page", "fixture_page"],
        observed_at__gte=timezone.now() - timedelta(days=90),
        expires_at__gt=timezone.now(),
    )
    if refs is not None:
        proof = proof.filter(pk__in=refs)
    ident = proof.order_by("pk").values_list("pk", flat=True).first()
    if not ident:
        return [], []
    return ["Your published services include less-than-truckload freight."], [
        str(ident)
    ]


def copy_for(purpose, policy, parent=None, claims=()):
    subject = (
        parent.subject
        if parent
        else "Your requested RebillGuard LTL review information"
    )
    if not subject.strip():
        raise Denied("subject_required")
    intro = {
        Purpose.OFFER: "Here is the RebillGuard information you requested.",
        Purpose.INQUIRY: "Thank you for your inquiry about RebillGuard.",
        Purpose.FOLLOWUP: "Following up on the RebillGuard information you requested.",
    }[purpose]
    detail = "For a review, the usual documents are the original quote, carrier invoice, rebill notice and supporting shipment records. Please use the intake page for documents."
    body = "\n\n".join(
        [
            intro,
            *claims,
            PRODUCT + " " + PRICE,
            detail,
            "Review the submission requirements at " + INTAKE,
            policy.legal_sender,
        ]
    )
    if purpose != Purpose.INQUIRY:
        body += (
            "\n"
            + policy.postal_address
            + "\n"
            + policy.disclosure
            + "\nTo stop commercial emails, reply with unsubscribe to "
            + policy.unsubscribe_address
            + "."
        )
    return subject, body


def binding(d):
    return digest(
        [
            str(d.pk),
            d.sender,
            d.recipient,
            str(d.contact_id),
            str(d.mailbox_id),
            d.subject,
            d.body,
            d.purpose,
            [
                str(d.parent_id),
                d.parent.thread.provider_id,
                d.parent.rfc_id,
                d.parent.references,
            ]
            if d.parent_id
            else None,
            str(d.campaign_id),
            d.campaign.fingerprint if d.campaign_id else "",
            str(d.permission_id),
            d.permission.fingerprint,
            str(d.policy_id),
            d.policy.fingerprint,
            d.evidence_refs,
            d.origin,
            d.expires_at.astimezone(UTC).isoformat(),
            d.logical_key,
        ]
    )


def logical(p, purpose, parent, followup):
    return digest(
        [
            p.contact.prospect.scope,
            p.address,
            purpose,
            str(parent.pk) if parent else "",
            followup.step.number if followup else 0,
        ]
    )


def wire_for(e):
    d = e.draft
    parent = d.parent
    refs = (
        tuple(dict.fromkeys([*parent.references[-14:], parent.rfc_id]))
        if parent
        else ()
    )
    return Wire(
        d.sender,
        d.recipient,
        d.subject,
        d.body,
        e.rfc_id,
        parent.thread.provider_id if parent else "",
        parent.rfc_id if parent else "",
        refs,
        d.policy.unsubscribe_address if d.purpose != Purpose.INQUIRY else "",
    )


@transaction.atomic
def create_draft(user, p, *, campaign=None, parent=None, followup=None, content=None):
    origin = operator(user, "communications.prepare_draft")
    return make_draft(
        origin, p, campaign=campaign, parent=parent, followup=followup, content=content
    )


def make_draft(origin, p, *, campaign=None, parent=None, followup=None, content=None):
    box = p.mailbox
    policy = eligible(
        box, p, p.purpose, campaign=campaign, parent=parent, followup=followup
    )
    claims, claim_refs = personalization(p.contact, p.purpose)
    subject, body = (
        content if content is not None else copy_for(p.purpose, policy, parent, claims)
    )
    header(subject, 200)
    if len(body) > 2400:
        raise Denied("message_length")
    proof = p.contact.proof
    refs = (
        [str(proof.pk)]
        if proof.state == ProofState.VERIFIED
        and proof.expires_at > timezone.now()
        and proof.prospect_id == p.contact.prospect_id
        else []
    )
    d = MessageDraft.objects.create(
        mailbox=box,
        permission=p,
        contact=p.contact,
        campaign=campaign,
        parent=parent,
        policy=policy,
        sender=box.address,
        recipient=p.address,
        purpose=p.purpose,
        subject=subject,
        body=body,
        evidence_refs=refs + claim_refs,
        origin=origin,
        expires_at=min(
            p.expires_at, policy.expires_at, timezone.now() + timedelta(days=2)
        ),
        logical_key=logical(p, p.purpose, parent, followup),
    )
    if followup:
        followup.draft, followup.state = d, "prepared"
        followup.save(update_fields=["draft", "state"])
    event(d, "message_drafted", origin)
    return d


def truthful_subject(subject):
    import re

    return not re.search(
        r"\b(guaranteed (recovery|savings)|free forever|act now|urgent payment)\b|https?://|\$[0-9]",
        subject,
        re.I,
    )


def checks(d):
    claims, _ = personalization(d.contact, d.purpose, d.evidence_refs)
    expected = copy_for(d.purpose, d.policy, d.parent, claims)
    p = d.permission
    return {
        "sender_identity": d.sender == d.mailbox.address
        and bool(d.policy.legal_sender),
        "recipient_identity": d.recipient == p.address == d.contact.address
        and d.contact_id == p.contact_id
        and d.mailbox_id == p.mailbox_id,
        "purpose": d.purpose == p.purpose and d.purpose in d.policy.purposes,
        "policy_version": current_policy(d.mailbox).pk == d.policy_id,
        "subject_and_thread": d.subject == expected[0]
        and truthful_subject(d.subject)
        and (
            not d.parent_id
            or bool(
                RFC.fullmatch(d.parent.rfc_id)
                and d.parent.thread.contact_id == d.contact_id
            )
        ),
        # The released format is a closed plain-text template. Arbitrary edits, new URLs,
        # attachments, invented claims, recipient headers and price changes fail closed.
        "approved_copy_pricing_intake_tone_footer": d.body == expected[1],
        "length": 0 < len(d.subject) <= 200 and 0 < len(d.body) <= 2400,
        "evidence": all(
            d.contact.prospect.evidence.filter(
                pk=ref,
                state=ProofState.VERIFIED,
                expires_at__gt=timezone.now(),
                source__scope=d.mailbox.scope,
            ).exists()
            for ref in d.evidence_refs
        )
        and (
            d.purpose == Purpose.INQUIRY or str(d.contact.proof_id) in d.evidence_refs
        ),
        "expiry": d.expires_at > timezone.now(),
    }


@transaction.atomic
def quality_review(d):
    lock(d.mailbox.scope)
    d = MessageDraft.objects.get(pk=d.pk)
    result = checks(d)
    return MessageReview.objects.create(
        draft=d,
        payload_digest=binding(d),
        checks=result,
        passed=all(result.values()),
        actor="service:communication-qa",
    )


def review_context(d):
    # Non-runnable operator record. Private content never becomes an AgentTask payload.
    definition, _ = AgentDefinition.objects.get_or_create(
        role="outbound_approval_record",
        prompt_version="p42-v1",
        defaults={"enabled": False, "model_alias": "fake"},
    )
    task, _ = AgentTask.objects.get_or_create(
        scope=governance.MAIL_SCOPE
        if d.mailbox.scope == Scope.SYNTHETIC
        else "private-mailbox",
        task_type=definition.role,
        key=str(d.pk),
        defaults={
            "agent": definition,
            "payload": {},
            "digest": digest({}),
            "state": State.SUCCEEDED,
            "correlation_id": d.correlation_id,
        },
    )
    return task


def revalidate(d, e=None, *, dispatch=False):
    followup = FollowUpTask.objects.filter(draft=d).first()
    policy = eligible(
        d.mailbox,
        d.permission,
        d.purpose,
        campaign=d.campaign,
        parent=d.parent,
        execution=e,
        followup=followup,
        dispatch=dispatch,
    )
    if (
        policy.pk != d.policy_id
        or not all(checks(d).values())
        or logical(d.permission, d.purpose, d.parent, followup) != d.logical_key
    ):
        raise Denied("qa_or_binding_denied")


@transaction.atomic
def submit(user, d, review):
    actor = operator(user, "communications.prepare_draft")
    lock(d.mailbox.scope)
    d = MessageDraft.objects.get(pk=d.pk)
    existing = OutboundExecution.objects.filter(draft=d, review=review).first()
    if existing:
        return existing
    if (
        review.draft_id != d.pk
        or not review.passed
        or review.payload_digest != binding(d)
        or review.actor == d.origin
    ):
        raise Denied("independent_qa_required")
    revalidate(d)
    if (
        OutboundExecution.objects.filter(
            mailbox__scope=d.mailbox.scope, logical_key=d.logical_key
        )
        .exclude(state__in=["cancelled", "definitively_failed"])
        .exists()
    ):
        raise Denied("duplicate_transmission")
    proposal = governance.propose(
        review_context(d),
        governance.MAIL,
        {"draft": d.pk, "review": review.pk, "digest": binding(d)},
        key=str(review.pk),
        proposer=actor,
        reason="review_exact_communication",
        evidence=d.evidence_refs,
        synthetic=d.mailbox.scope == Scope.SYNTHETIC,
        expires_at=d.expires_at,
    )
    if proposal.state != "pending":
        raise Denied("governance_policy_denied")
    uid = uuid4()
    e = OutboundExecution.objects.create(
        id=uid,
        draft=d,
        mailbox=d.mailbox,
        review=review,
        proposal=proposal,
        logical_key=d.logical_key,
        rfc_id="<" + uid.hex + "@" + d.sender.rsplit("@", 1)[1] + ">",
    )
    mark(e, "prepared", "exact_proposal")
    return e


def mark(e, state, reason):
    e.state = state
    e.save()
    DeliveryEvent.objects.create(execution=e, state=state, reason=reason)
    event(
        e, "communication_" + state, correlation=e.draft.correlation_id, reason=reason
    )


def reflect_review(p, actor):
    e = OutboundExecution.objects.select_for_update().get(proposal=p)
    if p.state == "approved":
        mark(e, "approved", "exact_payload_approved")
    elif p.state in {"rejected", "revoked"} and not e.started_at:
        mark(e, "cancelled", "approval_" + p.state)


def validate_proposal(p):
    e = OutboundExecution.objects.filter(proposal=p).first()
    if not e or e.state != "prepared":
        raise Denied("journal_required")
    d = e.draft
    if (
        p.payload
        != {"draft": str(d.pk), "review": str(e.review_id), "digest": binding(d)}
        or not e.review.passed
        or e.review.payload_digest != binding(d)
        or p.synthetic != (e.mailbox.scope == Scope.SYNTHETIC)
        or p.scope != review_context(d).scope
    ):
        raise Denied("payload_changed")
    revalidate(d, e)
    return e


@transaction.atomic
def approve(user, e):
    operator(user, "communications.approve_outbound")
    lock(e.mailbox.scope)
    governance.review(user, e.proposal, "approve")
    e.refresh_from_db()
    return e


def exact(e):
    d = e.draft
    p = ActionProposal.objects.select_for_update().get(pk=e.proposal_id)
    governance.running()
    governance.approved(p, governance.active(p.scope, p.synthetic))
    if (
        p.action != governance.MAIL
        or p.payload
        != {"draft": str(d.pk), "review": str(e.review_id), "digest": binding(d)}
        or not e.review.passed
        or e.review.payload_digest != binding(d)
    ):
        raise Denied("payload_changed")
    return p


def row_locked(e):
    lock(e.mailbox.scope)
    return OutboundExecution.objects.select_for_update().get(pk=e.pk)


@transaction.atomic
def reserve(e):
    e = row_locked(e)
    if e.state != "approved":
        raise Denied("dispatch_not_available")
    exact(e)
    revalidate(e.draft, e, dispatch=True)
    e.reserved_at, e.reservation = timezone.now(), uuid4()
    mark(e, "dispatch_reserved", "worker_claimed")
    return e.reservation


@transaction.atomic
def begin(e, token, provider):
    e = row_locked(e)
    if e.state != "dispatch_reserved" or e.reservation != token:
        raise Denied("dispatch_reservation_lost")
    p = exact(e)
    revalidate(e.draft, e, dispatch=True)
    check_identity(e.mailbox, provider, "send")
    wire = wire_for(e)
    provider.prepare(wire)
    e.started_at = timezone.now()
    mark(e, "dispatch_started", "before_provider_handoff")
    governance.consumed(p, "service:mail-dispatch", "dispatch_started")
    return wire


def handoff(box, wire):
    if connection.in_atomic_block:
        raise Denied("durable_commit_required")
    with transaction.atomic():
        lock(box.scope)
        e = (
            OutboundExecution.objects.select_for_update()
            .filter(mailbox=box, rfc_id=wire.rfc_id, state="dispatch_started")
            .first()
        )
        if (
            not e
            or wire_for(e) != wire
            or e.events.filter(state="provider_handoff").exists()
        ):
            raise Denied("single_handoff_required")
        p = e.proposal
        governance.running()
        if not (
            p.state == "consumed"
            and p.action == governance.MAIL
            and governance.valid(p, governance.active(p.scope, p.synthetic))
            and p.approved_digest == p.payload_digest
            and p.payload.get("digest") == binding(e.draft)
        ):
            raise Denied("approval_denied")
        revalidate(e.draft, e)
        DeliveryEvent.objects.create(
            execution=e, state="provider_handoff", reason="single_request_committed"
        )


@transaction.atomic
def accepted(e, receipt):
    e = row_locked(e)
    if e.state == "provider_accepted":
        return e
    if (
        e.state not in {"dispatch_started", "uncertain"}
        or not TOKEN.fullmatch(receipt.id)
        or not TOKEN.fullmatch(receipt.thread)
    ):
        raise Denied("unknown_provider_receipt")
    d = e.draft
    if d.parent_id and receipt.thread != d.parent.thread.provider_id:
        raise Denied("provider_thread_mismatch")
    thread, _ = CommunicationThread.objects.get_or_create(
        mailbox=d.mailbox, provider_id=receipt.thread, defaults={"contact": d.contact}
    )
    if thread.contact_id != d.contact_id:
        raise Denied("provider_thread_mismatch")
    e.accepted_at = timezone.now()
    msg, _ = CommunicationMessage.objects.get_or_create(
        mailbox=d.mailbox,
        provider_id=receipt.id,
        defaults={
            "thread": thread,
            "rfc_id": e.rfc_id,
            "direction": "outbound",
            "sender": d.sender,
            "recipient": d.recipient,
            "subject": d.subject,
            "references": list(wire_for(e).references),
            "occurred_at": e.started_at,
            "purpose": d.purpose,
            "campaign": d.campaign,
            "provenance": d.mailbox.mode,
            "correlation_id": d.correlation_id,
        },
    )
    if (
        msg.thread_id != thread.pk
        or msg.rfc_id != e.rfc_id
        or msg.recipient != d.recipient
    ):
        raise Denied("receipt_conflict")
    msg.purpose, msg.campaign, msg.correlation_id = (
        d.purpose,
        d.campaign,
        d.correlation_id,
    )
    msg.save(update_fields=["purpose", "campaign", "correlation_id"])
    e.provider_id, e.provider_thread, e.message = receipt.id, receipt.thread, msg
    mark(e, "provider_accepted", "provider_receipt")
    FollowUpTask.objects.filter(draft=d).update(execution=e, state="completed")
    return e


@transaction.atomic
def interrupted(e, token):
    e = row_locked(e)
    if e.reservation == token:
        if e.state == "dispatch_started":
            mark(e, "uncertain", "provider_handoff_unresolved")
        elif e.state == "dispatch_reserved":
            mark(e, "approved", "confirmed_before_handoff")
    return e


def dispatch(user, e, provider=None):
    operator(user, "communications.release_outbound")
    if connection.in_atomic_block:
        raise Denied("durable_commit_required")
    provider = provider or provider_for(e.mailbox)
    token = reserve(e)
    try:
        wire = begin(e, token, provider)
        receipt = provider.send(wire)
        return accepted(e, receipt)
    except Exception as exc:
        if getattr(exc, "code", None) == "definitive_provider_rejection":
            DeliveryEvent.objects.create(
                execution=e,
                state="rejection_evidence",
                reason="provider_invalid_argument",
            )
        interrupted(e, token)
        raise


@transaction.atomic
def reconcile_send(user, e, provider=None):
    operator(user, "communications.release_outbound")
    e = row_locked(e)
    if e.state != "uncertain":
        raise Denied("uncertain_execution_required")
    provider = provider or provider_for(e.mailbox)
    check_identity(e.mailbox, provider, "read")
    receipt = provider.reconcile(wire_for(e))
    if receipt:
        return accepted(e, receipt)
    DeliveryEvent.objects.create(
        execution=e, state="uncertain", reason="no_positive_sent_match"
    )
    return e


@transaction.atomic
def cancel_before_start(user, e):
    actor = operator(user, "communications.approve_outbound")
    e = row_locked(e)
    if e.started_at or e.state not in {"prepared", "approved", "dispatch_reserved"}:
        raise Denied("transmission_may_have_started")
    mark(e, "cancelled", "owner_cancelled_before_dispatch")
    event(e, "communication_cancelled_by_owner", actor)


@transaction.atomic
def confirm_failure(user, e):
    actor = operator(user, "communications.approve_outbound")
    e = row_locked(e)
    if (
        e.state != "uncertain"
        or actor in {e.proposal.proposer, e.proposal.reviewed_by}
        or not e.events.filter(
            state="rejection_evidence", reason="provider_invalid_argument"
        ).exists()
    ):
        raise Denied("independent_definitive_evidence_required")
    mark(e, "definitively_failed", "reviewed_provider_rejection")
    event(e, "definitive_rejection_reviewed", actor)


def recover():
    cutoff = timezone.now() - timedelta(minutes=2)
    stale = OutboundExecution.objects.filter(
        state__in=["dispatch_reserved", "dispatch_started"], reserved_at__lt=cutoff
    ).order_by("reserved_at")[:50]
    for e in stale:
        interrupted(e, e.reservation)
