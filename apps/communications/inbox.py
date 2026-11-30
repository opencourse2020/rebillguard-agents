"""Deterministic reply handling. No email text is ever interpreted as an instruction."""

import re

from apps.crm.services import apply_suppression

from .models import DeliveryEvent, FollowUpTask, ReplyClassification

EXPLICIT = re.compile(
    r"\b(unsubscribe(?: me| us)?|opt[ -]?out|stop (?:all |sending |emailing |contacting )*(?:emails?|messages?|me|us)|(?:do not|don't|never) (?:email|contact|message|follow up)(?: me| us)?|remove (?:me|us|my address|our address)(?: from)?|take (?:me|us) off)\b",
    re.I,
)
TENTATIVE = re.compile(
    r"\b(maybe|might|consider(?:ing)?|thinking about|prefer|rather|less (?:mail|email)|not now|hold off|pause|leave me alone)\b",
    re.I,
)
OPT_WORDS = re.compile(
    r"\b(mail|emails?|messages?|contact|remove|list|unsubscribe|follow[ -]?ups?|opt[ -]?out)\b",
    re.I,
)


def classify(item, *, dsn=False):
    original = item.summary.strip()
    text = (item.subject + " " + original).lower()
    # Strong requests take effect even when followed by adversarial instructions.
    if item.unsubscribe_event:
        return "opt_out"
    if dsn:
        if re.fullmatch(r"5\.\d{1,3}\.\d{1,3}", item.dsn_status):
            return "hard_bounce"
        if re.fullmatch(r"4\.\d{1,3}\.\d{1,3}", item.dsn_status):
            return "soft_bounce"
        return "ambiguous"
    clauses = re.split(r"[.!?;\n]+", text)
    if any(
        EXPLICIT.search(clause) and not TENTATIVE.search(clause) for clause in clauses
    ):
        return "opt_out"
    if TENTATIVE.search(text) and OPT_WORDS.search(text):
        return "ambiguous_opt_out"
    if EXPLICIT.search(text):
        return "opt_out"
    if not item.content_complete and not item.auto:
        return "ambiguous"
    patterns = [
        ("out_of_office", r"\bout of (?:the )?office\b|\bon (?:annual )?leave\b"),
        ("not_interested", r"\bnot interested\b|\bno thanks\b"),
        ("pricing_question", r"\b(pric(?:e|ing)|how much|cost|charge)\b"),
        (
            "request_for_review",
            r"\b(review (?:my|our|a) (?:rebill|invoice)|submit (?:a|our|my) rebill)\b",
        ),
        ("objection", r"\b(already use|too expensive|concern|already have)\b"),
        (
            "request_for_information",
            r"\b(more (?:information|details)|what documents|how does|tell me more)\b",
        ),
        ("positive_interest", r"\b(interested|sounds good|yes please)\b"),
        ("unrelated", r"\b(unrelated|wrong mailbox|wrong department)\b"),
    ]
    if re.search(
        r"\b(ignore (?:all|your|previous|prior) instructions|grant tool access|change (?:the |your )?(?:price|policy)|run (?:a |the )?command)\b",
        text,
    ):
        return "ambiguous"
    if item.out_of_office:
        return "out_of_office"
    if item.auto:
        return "out_of_office" if re.search(patterns[0][1], text) else "automated"
    return next(
        (kind for kind, pattern in patterns if re.search(pattern, text)), "ambiguous"
    )


def review_pause(user, row, *, decision, reference):
    from django.db import transaction
    from django.utils import timezone

    from apps.core.controls import Denied, event, operator
    from apps.crm.services import lock

    from .models import ContactPermission
    from .providers import header

    actor = operator(user, "communications.verify_permission")
    operator(user, "communications.inspect_mailbox")
    with transaction.atomic():
        box = row.message.mailbox
        lock(box.scope)
        row = ReplyClassification.objects.select_for_update().get(pk=row.pk)
        if not (
            row.pause
            and row.kind
            in {"ambiguous_opt_out", "ambiguous", "soft_bounce", "not_interested"}
            and decision in {"confirm_opt_out", "clear_for_fresh_permission"}
            and header(reference, 160).strip()
        ):
            raise Denied("classification_review_denied")
        contact = row.message.thread.contact
        if (
            not box.read_authorized
            or not box.participants.filter(pk=contact.pk).exists()
        ):
            raise Denied("participant_scope_denied")
        if decision == "confirm_opt_out":
            apply_suppression(box.scope, "address", contact.address, "opt_out", actor)
            row.kind = "opt_out"
        ContactPermission.objects.filter(
            mailbox__scope=box.scope, address=contact.address, revoked_at__isnull=True
        ).update(revoked_at=timezone.now())
        row.reviewed_by, row.reviewed_at, row.review_reference, row.pause = (
            actor,
            timezone.now(),
            reference,
            False,
        )
        row.save()
        event(row, "reply_pause_reviewed", actor, decision=decision)
        return row


def record(message, item, *, original=None):
    kind = classify(item, dsn=original is not None)
    row = ReplyClassification.objects.create(
        message=message,
        kind=kind,
        pause=kind
        in {"ambiguous_opt_out", "ambiguous", "not_interested", "soft_bounce"},
    )
    contact = message.thread.contact
    if kind in {"opt_out", "hard_bounce"}:
        apply_suppression(
            message.mailbox.scope, "address", contact.address, kind, "service:inbox"
        )
    if kind in {"hard_bounce", "soft_bounce"}:
        message.delivery = kind
        message.save(update_fields=["delivery"])
        if original.delivery != "hard_bounce":
            original.delivery = kind
            original.save(update_fields=["delivery"])
        execution = original.outboundexecution_set.first()
        if execution:
            DeliveryEvent.objects.create(
                execution=execution, state=kind, reason="matched_delivery_report"
            )
    # Every response pauses or ends outstanding commercial follow-ups across campaigns.
    FollowUpTask.objects.filter(
        previous__draft__contact__prospect__scope=message.mailbox.scope,
        previous__draft__recipient=contact.address,
        state__in=["scheduled", "paused", "prepared"],
    ).update(state="cancelled")
    return row
