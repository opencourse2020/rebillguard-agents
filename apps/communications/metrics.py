from collections import Counter

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.core.controls import Denied, operator
from apps.crm.qualification import ready
from apps.crm.services import lock

from .models import (
    CampaignEnrollment,
    CommunicationMessage,
    ContactPermission,
    FollowUpTask,
    MessageDraft,
    OutboundExecution,
    Purpose,
    ReplyClassification,
)
from .policy import eligible, validate_permission


@transaction.atomic
def metrics(user, box):
    operator(user, "communications.inspect_mailbox")
    lock(box.scope)
    contacts = box.participants.filter(prospect__scope=box.scope)
    prospects = {c.prospect_id: c.prospect for c in contacts}
    verified, sendable = set(), set()
    for p in ContactPermission.objects.filter(
        mailbox=box, revoked_at=None, expires_at__gt=timezone.now()
    ):
        try:
            validate_permission(box, p, p.purpose)
        except Denied:
            continue
        verified.add(p.contact.prospect_id)
        if p.purpose == Purpose.INQUIRY:
            parent = (
                p.thread.messages.filter(direction="inbound")
                .order_by("-occurred_at")
                .first()
                if p.thread_id
                else None
            )
            candidates = [(None, parent)]
        else:
            candidates = [
                (e.campaign, None)
                for e in CampaignEnrollment.objects.filter(
                    campaign__mailbox=box, contact=p.contact, active=True
                )
            ]
        for campaign, parent in candidates:
            try:
                eligible(box, p, p.purpose, campaign=campaign, parent=parent)
                sendable.add(p.contact.prospect_id)
                break
            except Denied:
                pass
    runs = OutboundExecution.objects.filter(mailbox=box)
    states = Counter(runs.values_list("state", flat=True))
    kinds = Counter(
        ReplyClassification.objects.filter(message__mailbox=box).values_list(
            "kind", flat=True
        )
    )
    human = [
        "positive_interest",
        "request_for_information",
        "pricing_question",
        "request_for_review",
        "objection",
        "not_interested",
        "opt_out",
        "ambiguous_opt_out",
    ]
    replies = sum(kinds[k] for k in human)
    accepted = states["provider_accepted"]
    answered = (
        CommunicationMessage.objects.filter(
            mailbox=box,
            direction="inbound",
            classification__kind__in=human,
            thread__messages__outboundexecution__state="provider_accepted",
            occurred_at__gt=F("thread__messages__outboundexecution__started_at"),
        )
        .values("thread_id")
        .distinct()
        .count()
    )
    threads = (
        runs.filter(state="provider_accepted", message__isnull=False)
        .values("message__thread_id")
        .distinct()
        .count()
    )
    return {
        "eligible_prospects": len(sendable),
        "research_ready": sum(ready(p) for p in prospects.values()),
        "permission_verified_prospects": len(verified),
        "enrollments": CampaignEnrollment.objects.filter(campaign__mailbox=box).count(),
        "drafts": MessageDraft.objects.filter(mailbox=box).count(),
        "approved": runs.filter(events__state="approved").distinct().count(),
        "provider_accepted": accepted,
        "definitively_failed": states["definitively_failed"],
        "uncertain": states["uncertain"],
        "hard_bounces": kinds["hard_bounce"],
        "soft_bounces": kinds["soft_bounce"],
        "replies": replies,
        "positive_replies": kinds["positive_interest"],
        "opt_outs": kinds["opt_out"],
        "information_requests": kinds["request_for_information"],
        "review_interest": kinds["request_for_review"],
        "followups_completed": FollowUpTask.objects.filter(
            previous__mailbox=box, state="completed"
        ).count(),
        "positive_reply_fraction": {
            "numerator": kinds["positive_interest"],
            "denominator": replies,
            "rate": kinds["positive_interest"] / replies if replies else None,
        },
        "answered_thread_fraction": {
            "numerator": answered,
            "denominator": threads,
            "rate": answered / threads if threads else None,
        },
    }
