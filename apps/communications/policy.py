"""Owner decisions and deterministic release conditions, serialized with P4.1 CRM writes."""

from datetime import UTC, timedelta
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.core.controls import Denied, digest, event, operator
from apps.crm.models import BusinessContact, Lifecycle, ProofState, Scope
from apps.crm.qualification import ready, snapshot
from apps.crm.services import lock, suppressions_for

from .models import (
    Campaign,
    CampaignEnrollment,
    ChannelPolicy,
    CommunicationMessage,
    ContactPermission,
    MailboxConnection,
    MailboxSyncCursor,
    OutboundExecution,
    Purpose,
    ReplyClassification,
)
from .providers import TOKEN, address, header
from .sync import selection

CENTRAL = ZoneInfo("America/Chicago")
INQUIRIES = {
    "pricing_question",
    "request_for_information",
    "request_for_review",
    "positive_interest",
}
IN_FLIGHT = (
    "prepared",
    "approved",
    "dispatch_reserved",
    "dispatch_started",
    "uncertain",
)
BUSINESS_START, BUSINESS_END = 9, 17


def sending_window_clock(now):
    """Wall clock for the Chicago weekday and opening-hours check."""
    return now.astimezone(CENTRAL)


@transaction.atomic
def authorize_mailbox(
    user, *, scope, mailbox, mode, label, contacts, read=False, send=False
):
    actor = operator(user, "communications.authorize_mailbox")
    lock(scope)
    mailbox = address(mailbox)
    if (
        (scope == Scope.SYNTHETIC) != (mode in {"fake", "mock_gmail"})
        or (scope == Scope.SYNTHETIC) != mailbox.endswith(".invalid")
        or (
            scope == Scope.PUBLIC
            and (mode != "live_gmail" or mailbox != settings.GMAIL_EXPECTED_MAILBOX)
        )
        or not label.startswith("Label_")
        or not TOKEN.fullmatch(label)
    ):
        raise Denied("mailbox_configuration_denied")
    contacts = list(contacts)
    if len(contacts) > 200 or any(
        c.prospect.scope != scope
        or (scope == Scope.SYNTHETIC) != address(c.address).endswith(".invalid")
        for c in contacts
    ):
        raise Denied("participant_scope_denied")
    row, _ = MailboxConnection.objects.get_or_create(
        address=mailbox, defaults={"scope": scope, "label": label, "mode": mode}
    )
    if row.scope != scope or row.mode != mode:
        raise Denied("mailbox_configuration_denied")
    row.read_authorized, row.send_authorized, row.label, row.authorized_by = (
        read,
        send,
        label,
        actor,
    )
    row.save()
    row.participants.set(contacts)
    event(row, "mailbox_authorization_changed", actor, read=read, send=send)
    return row


def policy_hash(p):
    return digest(
        [
            str(p.mailbox_id),
            p.version,
            p.purposes,
            p.legal_sender,
            p.postal_address,
            p.unsubscribe_address,
            p.disclosure,
            p.approved_by,
            p.expires_at.astimezone(UTC).isoformat(),
        ]
    )


@transaction.atomic
def approve_policy(
    user,
    box,
    *,
    version,
    purposes,
    legal_sender,
    postal_address,
    unsubscribe_address,
    disclosure,
    expires_at,
    identity_and_postal_verified=False,
    unsubscribe_verified=False,
):
    actor = operator(user, "communications.activate_campaign")
    lock(box.scope)
    purposes = sorted(set(purposes))
    if not (
        identity_and_postal_verified
        and unsubscribe_verified
        and purposes
        and set(purposes) <= set(Purpose.values)
        and expires_at > timezone.now()
        and len(header(legal_sender, 100).strip()) >= 3
        and len(header(postal_address, 220).strip()) >= 12
        and header(disclosure, 120).strip()
        and address(unsubscribe_address) == box.address
    ):
        raise Denied("sender_compliance_unverified")
    if ChannelPolicy.objects.filter(mailbox=box, version__gte=version).exists():
        raise Denied("obsolete_channel_policy")
    p = ChannelPolicy(
        mailbox=box,
        version=version,
        purposes=purposes,
        legal_sender=legal_sender,
        postal_address=postal_address,
        unsubscribe_address=unsubscribe_address,
        disclosure=disclosure,
        approved_by=actor,
        expires_at=expires_at,
    )
    p.fingerprint = policy_hash(p)
    p.save()
    event(p, "channel_policy_verified", actor)
    return p


def current_policy(box):
    p = ChannelPolicy.objects.filter(mailbox=box).order_by("-version").first()
    if not p or p.expires_at <= timezone.now() or p.fingerprint != policy_hash(p):
        raise Denied("channel_policy_unavailable")
    return p


def permission_hash(p):
    return digest(
        [
            str(p.mailbox_id),
            str(p.contact_id),
            p.address,
            p.purpose,
            p.basis,
            str(p.thread_id),
            p.evidence_reference,
            p.expires_at.astimezone(UTC).isoformat(),
            p.verified_by,
        ]
    )


@transaction.atomic
def verify_permission(
    user, box, contact, *, purpose, basis, reference, expires_at, thread=None
):
    actor = operator(user, "communications.verify_permission")
    lock(box.scope)
    if (
        not box.participants.filter(pk=contact.pk, prospect__scope=box.scope).exists()
        or purpose not in Purpose.values
        or basis not in {"explicit_opt_in", "requested_conversation"}
        or expires_at <= timezone.now()
        or not header(reference, 160).strip()
        or (purpose in {Purpose.INQUIRY, Purpose.FOLLOWUP} and not thread)
        or (basis == "requested_conversation" and not thread)
        or (
            thread
            and (
                thread.mailbox_id != box.pk
                or thread.contact_id != contact.pk
                or (
                    (basis == "requested_conversation" or purpose == Purpose.INQUIRY)
                    and not thread.messages.filter(
                        direction="inbound", classification__kind__in=INQUIRIES
                    ).exists()
                )
            )
        )
    ):
        raise Denied("permission_basis_denied")
    ContactPermission.objects.filter(
        mailbox=box,
        contact=contact,
        purpose=purpose,
        thread=thread,
        revoked_at__isnull=True,
    ).update(revoked_at=timezone.now())
    p = ContactPermission(
        mailbox=box,
        contact=contact,
        address=address(contact.address),
        purpose=purpose,
        basis=basis,
        evidence_reference=reference,
        thread=thread,
        verified_by=actor,
        expires_at=expires_at,
    )
    p.fingerprint = permission_hash(p)
    p.save()
    event(p, "contact_permission_verified", actor)
    return p


@transaction.atomic
def revoke(user, p):
    actor = operator(user, "communications.verify_permission")
    lock(p.mailbox.scope)
    p.revoked_at = timezone.now()
    p.save(update_fields=["revoked_at"])
    event(p, "contact_permission_revoked", actor)


def campaign_hash(c):
    steps = (
        list(
            c.sequence.sequencestep_set.order_by("number").values_list(
                "number", "business_days", "purpose"
            )
        )
        if c.sequence_id
        else []
    )
    seq = (
        [
            str(c.sequence_id),
            c.sequence.max_followups,
            c.sequence.minimum_business_days,
            steps,
        ]
        if c.sequence_id
        else []
    )
    return digest(
        [
            str(c.mailbox_id),
            str(c.policy_id),
            c.name,
            c.segment,
            c.audience_cap,
            c.objective,
            c.hypothesis,
            seq,
            c.approved_by,
            c.enterprise_by,
        ]
    )


@transaction.atomic
def activate_campaign(user, c):
    actor = operator(user, "communications.activate_campaign")
    lock(c.mailbox.scope)
    p = current_policy(c.mailbox)
    if (
        c.segment not in {"smb", "large"}
        or not (
            1 <= c.audience_cap <= 100 and c.objective.strip() and c.hypothesis.strip()
        )
        or Purpose.OFFER not in p.purposes
    ):
        raise Denied("campaign_denied")
    if c.sequence_id and (
        c.sequence.max_followups > 2
        or c.sequence.minimum_business_days < 4
        or any(
            s.number not in {1, 2}
            or s.business_days < 4
            or s.purpose != Purpose.FOLLOWUP
            for s in c.sequence.sequencestep_set.all()
        )
    ):
        raise Denied("sequence_denied")
    c.enterprise_by = (
        operator(user, "communications.authorize_enterprise")
        if c.segment == "large"
        else ""
    )
    c.policy, c.approved_by, c.active = p, actor, True
    c.fingerprint = campaign_hash(c)
    c.save()
    event(c, "campaign_activated", actor)
    return c


@transaction.atomic
def enroll(user, c, contact):
    operator(user, "communications.activate_campaign")
    lock(c.mailbox.scope)
    c = Campaign.objects.get(pk=c.pk)
    if not (
        c.active
        and c.policy_id == current_policy(c.mailbox).pk
        and c.fingerprint == campaign_hash(c)
        and c.mailbox.participants.filter(
            pk=contact.pk, prospect__scope=c.mailbox.scope
        ).exists()
    ):
        raise Denied("campaign_denied")
    existing = c.enrollments.filter(contact=contact).first()
    if existing:
        return existing
    if c.enrollments.count() >= c.audience_cap:
        raise Denied("audience_limit")
    return CampaignEnrollment.objects.create(campaign=c, contact=contact)


def fresh(box):
    return MailboxSyncCursor.objects.filter(
        mailbox=box,
        status="current",
        completed_at__gte=timezone.now() - timedelta(minutes=30),
        completed_at__lte=timezone.now(),
        selection_digest=selection(box),
    ).exists()


def business_due(at, days):
    local = at.astimezone(CENTRAL)
    for _ in range(max(4, days)):
        local += timedelta(days=1)
        while local.weekday() >= 5:
            local += timedelta(days=1)
    return local


def validate_permission(box, p, purpose):
    contact = p.contact
    if (
        p.mailbox_id != box.pk
        or p.address != contact.address
        or p.purpose != purpose
        or p.fingerprint != permission_hash(p)
        or p.basis not in {"explicit_opt_in", "requested_conversation"}
        or p.revoked_at
        or p.expires_at <= timezone.now()
        or contact.prospect.scope != box.scope
        or contact.delivery in {"hard_bounce", "invalid"}
        or not box.participants.filter(pk=contact.pk).exists()
        or BusinessContact.objects.filter(
            address=contact.address, prospect__scope=box.scope
        ).count()
        != 1
    ):
        raise Denied("contact_permission_denied")
    if p.thread_id and (
        p.thread.mailbox_id != box.pk or p.thread.contact_id != contact.pk
    ):
        raise Denied("thread_scope_denied")
    if suppressions_for(
        contact.prospect, [contact.address]
    ).exists() or contact.prospect.status in {Lifecycle.ARCHIVED, Lifecycle.SUPPRESSED}:
        raise Denied("suppressed")
    if ReplyClassification.objects.filter(
        message__thread__contact__address=contact.address,
        message__mailbox__scope=box.scope,
        pause=True,
    ).exists():
        raise Denied("reply_requires_review")


@transaction.atomic
def eligible(
    box,
    p,
    purpose,
    *,
    campaign=None,
    parent=None,
    execution=None,
    followup=None,
    dispatch=False,
):
    lock(box.scope)
    box = MailboxConnection.objects.get(pk=box.pk)
    p = ContactPermission.objects.select_related(
        "contact__prospect", "contact__proof", "thread"
    ).get(pk=p.pk)
    policy = current_policy(box)
    if not (
        box.send_authorized
        and box.read_authorized
        and purpose in policy.purposes
        and fresh(box)
    ):
        raise Denied("mailbox_or_purpose_unavailable")
    validate_permission(box, p, purpose)
    contact = p.contact
    if parent and (
        parent.mailbox_id != box.pk
        or parent.thread.contact_id != contact.pk
        or not parent.rfc_id
    ):
        raise Denied("thread_scope_denied")
    if p.thread_id and (not parent or p.thread_id != parent.thread_id):
        raise Denied("permission_thread_mismatch")
    if purpose == Purpose.INQUIRY and (
        not parent
        or parent.direction != "inbound"
        or parent.classification.kind not in INQUIRIES
        or not p.thread_id
    ):
        raise Denied("inquiry_not_requested")
    if campaign:
        campaign = Campaign.objects.get(pk=campaign.pk)
        if (
            not campaign.active
            or campaign.mailbox_id != box.pk
            or campaign.policy_id != policy.pk
            or campaign_hash(campaign) != campaign.fingerprint
            or not campaign.enrollments.filter(contact=contact, active=True).exists()
            or campaign.enrollments.count() > campaign.audience_cap
        ):
            raise Denied("campaign_denied")
    data, facts = snapshot(contact.prospect)
    if (
        purpose == Purpose.INQUIRY
        and "large" in facts.get("size", [])
        and not (campaign and campaign.segment == "large" and campaign.enterprise_by)
    ):
        raise Denied("segment_denied")
    if purpose != Purpose.INQUIRY:
        if not campaign:
            raise Denied("campaign_required")
        if (
            contact.proof.state != ProofState.VERIFIED
            or str(contact.proof_id) not in data["evidence_ids"]
            or contact.proof.prospect_id != contact.prospect_id
            or contact.proof.claim != "contact"
            or contact.proof.value != contact.address
        ):
            raise Denied("contact_evidence_stale")
        size = set(facts.get("size", []))
        if (
            size == {"large"}
            and not (campaign.segment == "large" and campaign.enterprise_by)
        ) or (
            size != {"large"}
            and not (
                size in ({"small"}, {"estimated_small"}) and campaign.segment == "smb"
            )
        ):
            raise Denied("segment_denied")
        if purpose == Purpose.OFFER and (
            not ready(contact.prospect)
            or CommunicationMessage.objects.filter(
                mailbox__scope=box.scope,
                thread__contact__prospect=contact.prospect,
                direction="outbound",
            ).exists()
        ):
            raise Denied("qualification_or_history_denied")
        if purpose == Purpose.FOLLOWUP:
            if not (
                followup
                and parent
                and followup.previous.message_id == parent.pk
                and followup.previous.state == "provider_accepted"
                and followup.previous.draft.campaign_id == campaign.pk
                and followup.step.sequence_id == campaign.sequence_id
                and 1 <= followup.step.number <= min(2, campaign.sequence.max_followups)
                and business_due(
                    followup.previous.accepted_at,
                    max(
                        followup.step.business_days,
                        campaign.sequence.minimum_business_days,
                    ),
                )
                <= followup.due
                <= timezone.now()
                and followup.state in {"scheduled", "paused", "prepared"}
                and not (set(data["blockers"]) - {"previously_contacted"})
                and not CommunicationMessage.objects.filter(
                    mailbox__scope=box.scope,
                    thread__contact__address=contact.address,
                    direction="inbound",
                    occurred_at__gte=parent.occurred_at,
                ).exists()
            ):
                raise Denied("followup_denied")
    other = OutboundExecution.objects.filter(
        mailbox__scope=box.scope, draft__recipient=contact.address, state__in=IN_FLIGHT
    )
    if execution:
        other = other.exclude(pk=execution.pk)
    if other.exists():
        raise Denied("prior_transmission_pending")
    if dispatch:
        now = timezone.now()
        window = sending_window_clock(now)
        if window.weekday() >= 5 or not BUSINESS_START <= window.hour < BUSINESS_END:
            raise Denied("sending_window_closed")
        midnight = now.astimezone(CENTRAL).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        if (
            OutboundExecution.objects.filter(
                mailbox__scope=box.scope,
                started_at__gte=midnight,
                started_at__lt=midnight + timedelta(days=1),
            ).count()
            >= 5
        ):
            raise Denied("daily_send_limit")
    return policy
