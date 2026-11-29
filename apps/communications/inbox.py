"""Deterministic reply handling. No email text is ever interpreted as an instruction."""

import re

from apps.crm.services import apply_suppression

from .models import FollowUpTask, ReplyClassification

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
    if item.out_of_office:
        return "out_of_office"
    if item.auto:
        return "out_of_office" if re.search(patterns[0][1], text) else "automated"
    return next(
        (kind for kind, pattern in patterns if re.search(pattern, text)), "ambiguous"
    )


def record(message, item, *, dsn=False):
    kind = classify(item, dsn=dsn)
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
    # Every response pauses or ends outstanding commercial follow-ups across campaigns.
    FollowUpTask.objects.filter(
        previous__draft__contact__prospect__scope=message.mailbox.scope,
        previous__draft__recipient=contact.address,
        state__in=["scheduled", "paused", "prepared"],
    ).update(state="cancelled")
    return row
