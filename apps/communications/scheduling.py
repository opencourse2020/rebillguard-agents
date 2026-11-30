"""Follow-up notifications prepare a fresh proposal and never authorize a send."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.controls import Denied, operator
from apps.crm.services import lock

from .models import ContactPermission, FollowUpTask, Purpose
from .outbound import recover
from .policy import business_due, campaign_hash, eligible


@transaction.atomic
def schedule(user, previous):
    actor = operator(user, "communications.prepare_draft")
    operator(user, "communications.inspect_mailbox")
    d = previous.draft
    lock(d.mailbox.scope)
    campaign = d.campaign
    if (
        previous.state != "provider_accepted"
        or not previous.message_id
        or not campaign
        or not campaign.active
        or not campaign.sequence_id
        or campaign_hash(campaign) != campaign.fingerprint
    ):
        raise Denied("followup_denied")
    prior = FollowUpTask.objects.filter(execution=previous).first()
    number = prior.step.number + 1 if prior else 1
    if number > min(2, campaign.sequence.max_followups):
        raise Denied("sequence_complete")
    step = campaign.sequence.sequencestep_set.filter(
        number=number, purpose=Purpose.FOLLOWUP
    ).first()
    if not step:
        raise Denied("sequence_complete")
    due = business_due(
        previous.accepted_at,
        max(step.business_days, campaign.sequence.minimum_business_days),
    )
    row, _ = FollowUpTask.objects.get_or_create(
        previous=previous, step=step, defaults={"due": due, "requested_by": actor}
    )
    return row


@transaction.atomic
def prepare_due(pk):
    from .workflow import queue

    row = FollowUpTask.objects.select_related("previous__draft__mailbox", "step").get(
        pk=pk
    )
    d = row.previous.draft
    lock(d.mailbox.scope)
    row.refresh_from_db()
    if (
        row.due > timezone.now()
        or row.state not in {"scheduled", "paused"}
        or row.job_id
    ):
        return
    actor = (
        get_user_model()
        .objects.filter(
            pk=row.requested_by.removeprefix("user:"), is_active=True, is_staff=True
        )
        .first()
    )
    p = (
        ContactPermission.objects.filter(
            mailbox=d.mailbox,
            contact=d.contact,
            thread=row.previous.message.thread,
            purpose=Purpose.FOLLOWUP,
            revoked_at=None,
            expires_at__gt=timezone.now(),
        )
        .order_by("-created_at")
        .first()
    )
    try:
        if (
            not actor
            or not actor.has_perms(
                ["communications.prepare_draft", "communications.inspect_mailbox"]
            )
            or not p
        ):
            raise Denied("fresh_permission_required")
        eligible(
            d.mailbox,
            p,
            Purpose.FOLLOWUP,
            campaign=d.campaign,
            parent=row.previous.message,
            followup=row,
        )
        if d.mailbox.mode == "live_gmail":
            # Prepare only deterministic private copy. No mailbox data enters the agent runtime.
            from .outbound import create_draft

            create_draft(
                actor, p, campaign=d.campaign, parent=row.previous.message, followup=row
            )
        else:
            queue(
                actor,
                "sales",
                d.mailbox,
                permission=p,
                campaign=d.campaign,
                message=row.previous.message,
                key="follow-" + str(row.pk),
                followup=row,
            )
    except Denied:
        row.state = "paused"
        row.next_check_at = timezone.now() + timedelta(minutes=15)
        row.save(update_fields=["state", "next_check_at"])


def tick():
    recover()
    for pk in (
        FollowUpTask.objects.filter(
            Q(next_check_at=None) | Q(next_check_at__lte=timezone.now()),
            state__in=["scheduled", "paused"],
            job__isnull=True,
            due__lte=timezone.now(),
        )
        .order_by("due")
        .values_list("pk", flat=True)[:25]
    ):
        prepare_due(pk)
