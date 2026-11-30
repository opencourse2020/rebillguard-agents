"""Restartable, scoped Gmail History synchronization and preview-bound CRM import."""

from django.db import transaction
from django.utils import timezone

from apps.core.controls import Denied, digest, event, operator
from apps.crm.models import HistoricalContact
from apps.crm.schemas import History
from apps.crm.services import ingest_history, lock

from . import inbox
from .models import (
    CommunicationMessage,
    CommunicationThread,
    MailboxConnection,
    MailboxSyncCursor,
    PendingDeliveryReport,
)
from .providers import (
    RFC,
    TOKEN,
    MailItem,
    ProviderError,
    address,
    check_identity,
    header,
    provider_for,
)


def selection(box):
    return digest(
        [
            box.scope,
            box.address,
            box.label,
            box.mode,
            box.read_authorized,
            box.authorized_by,
            sorted(str(pk) for pk in box.participants.values_list("pk", flat=True)),
        ]
    )


def persist(box, item):
    if not (
        box.label in item.labels
        and TOKEN.fullmatch(item.id)
        and TOKEN.fullmatch(item.thread)
    ):
        return
    sender, recipient = address(item.sender), address(item.recipient)
    if (sender == box.address) == (recipient == box.address):
        return
    outbound = sender == box.address
    participant = recipient if outbound else sender
    anchor = None
    if not outbound and item.dsn_recipient and RFC.fullmatch(item.original_id):
        matches = list(
            CommunicationMessage.objects.filter(
                mailbox=box,
                rfc_id=item.original_id,
                direction="outbound",
                recipient=address(item.dsn_recipient),
            )[:2]
        )
        if len(matches) > 1:
            return
        anchor = matches[0] if matches else None
        if item.sender.split("@")[0].lower() not in {"mailer-daemon", "postmaster"}:
            return
        if not anchor:
            if box.participants.filter(
                address=address(item.dsn_recipient), prospect__scope=box.scope
            ).exists():
                PendingDeliveryReport.objects.get_or_create(
                    mailbox=box,
                    provider_id=item.id,
                    defaults={
                        "original_id": item.original_id,
                        "fields": item.model_copy(update={"summary": ""}).model_dump(
                            mode="json"
                        ),
                    },
                )
            return
        participant = anchor.recipient
    contacts = list(
        box.participants.filter(address=participant, prospect__scope=box.scope)[:2]
    )
    if len(contacts) != 1:
        return
    thread, _ = CommunicationThread.objects.get_or_create(
        mailbox=box, provider_id=item.thread, defaults={"contact": contacts[0]}
    )
    if thread.contact_id != contacts[0].pk:
        return
    msg, created = CommunicationMessage.objects.get_or_create(
        mailbox=box,
        provider_id=item.id,
        defaults=dict(
            thread=thread,
            rfc_id=item.rfc_id if RFC.fullmatch(item.rfc_id) else "",
            references=list(
                dict.fromkeys(
                    [r for r in item.references if RFC.fullmatch(r)]
                    + ([anchor.rfc_id] if anchor else [])
                )
            )[-16:],
            direction="outbound" if outbound else "inbound",
            sender=sender,
            recipient=recipient,
            subject=header(item.subject, 200),
            summary=item.summary[:1000],
            occurred_at=item.at,
            provenance=box.mode,
        ),
    )
    if outbound and msg.rfc_id:
        for pending in PendingDeliveryReport.objects.filter(
            mailbox=box, original_id=msg.rfc_id
        ).order_by("pk")[:100]:
            persist(box, MailItem.model_validate(pending.fields))
            pending.delete()
    if created and not outbound:
        inbox.record(msg, item, original=anchor)
    return msg


def checkpoint(cursor):
    return (
        cursor.selection_digest,
        cursor.phase,
        cursor.snapshot_id,
        cursor.page_token,
        cursor.history_id,
    )


@transaction.atomic
def start_page(box, provider):
    lock(box.scope)
    box = MailboxConnection.objects.get(pk=box.pk)
    ident = check_identity(box, provider, "read")
    if (
        not ident.history.isdecimal()
        or not box.label.startswith("Label_")
        or not TOKEN.fullmatch(box.label)
    ):
        raise Denied("mailbox_selection_denied")
    cursor, _ = MailboxSyncCursor.objects.get_or_create(mailbox=box)
    selected = selection(box)
    if selected != cursor.selection_digest:
        cursor.phase, cursor.history_id, cursor.page_token, cursor.snapshot_id = (
            "initial",
            "",
            "",
            "",
        )
        cursor.selection_digest = selected
    if cursor.phase == "initial" and not cursor.snapshot_id:
        cursor.snapshot_id = ident.history
    cursor.status, cursor.heartbeat = "syncing", timezone.now()
    cursor.save()
    return checkpoint(cursor), box.label


def synchronize(user, box, provider=None, *, max_pages=10):
    operator(user, "communications.operate_mailbox")
    provider = provider or provider_for(box)
    for _ in range(max(1, min(50, max_pages))):
        mark = None
        try:
            mark, label = start_page(box, provider)
            selected, phase, snapshot, token, history = mark
            page = (
                provider.initial(label, token)
                if phase == "initial"
                else provider.changes(label, history, token)
            )
            with transaction.atomic():
                lock(box.scope)
                current = MailboxConnection.objects.get(pk=box.pk)
                c = MailboxSyncCursor.objects.select_for_update().get(mailbox=current)
                if (
                    not current.read_authorized
                    or selection(current) != selected
                    or checkpoint(c) != mark
                ):
                    continue
                for item in sorted(page.items, key=lambda i: (i.at, i.id)):
                    persist(current, item)
                c.page_token = page.next_token
                if not c.page_token:
                    if phase == "initial":
                        c.phase, c.history_id, c.snapshot_id = (
                            "incremental",
                            snapshot,
                            "",
                        )
                    else:
                        if not page.high_water.isdecimal() or int(
                            page.high_water
                        ) < int(history):
                            raise ProviderError("invalid_cursor")
                        c.history_id, c.completed_at, c.status = (
                            page.high_water,
                            timezone.now(),
                            "current",
                        )
                c.heartbeat = timezone.now()
                c.save()
                if c.status == "current":
                    return c
        except (Denied, ProviderError) as exc:
            with transaction.atomic():
                lock(box.scope)
                c, _ = MailboxSyncCursor.objects.get_or_create(mailbox=box)
                if mark is not None and checkpoint(c) != mark:
                    continue
                c.status = (
                    str(exc)
                    if isinstance(exc, ProviderError)
                    or str(exc)
                    in {
                        "wrong_mailbox",
                        "mailbox_capability_denied",
                        "live_mailbox_disabled",
                        "oauth_scope_denied",
                    }
                    else "sync_denied"
                )
                c.heartbeat = timezone.now()
                if c.status == "cursor_expired":
                    c.phase, c.history_id, c.snapshot_id, c.page_token = (
                        "initial",
                        "",
                        "",
                        "",
                    )
                c.save()
            if c.status == "cursor_expired":
                continue
            raise
    return MailboxSyncCursor.objects.get(mailbox=box)


@transaction.atomic
def reconcile_history(user, box, *, preview_digest=None):
    operator(user, "communications.inspect_mailbox")
    actor = operator(user, "crm.import_history")
    lock(box.scope)
    box = MailboxConnection.objects.get(pk=box.pk)
    if not box.read_authorized:
        raise Denied("mailbox_capability_denied")
    changes = []
    messages = (
        CommunicationMessage.objects.filter(
            mailbox=box,
            history__isnull=True,
            thread__contact__in=box.participants.all(),
        )
        .select_related("thread__contact__prospect", "classification")
        .order_by("occurred_at", "pk")[:200]
    )
    for m in messages:
        contact = m.thread.contact
        if contact.prospect.scope != box.scope:
            raise Denied("history_scope_denied")
        kind = getattr(getattr(m, "classification", None), "kind", "")
        row = History(
            company=contact.prospect.legal_name,
            domain=contact.prospect.domain,
            address=contact.address,
            communicated_on=m.occurred_at.date(),
            medium="email",
            external_reference="mail:" + str(box.pk) + ":" + digest(m.provider_id),
            delivery=m.delivery
            if m.delivery in {"hard_bounce", "soft_bounce"}
            else "sent"
            if m.direction == "outbound"
            else "unknown",
            reply="replied"
            if kind
            and kind
            not in {
                "hard_bounce",
                "soft_bounce",
                "automated",
                "out_of_office",
                "unrelated",
            }
            else "unknown",
            opt_out=True if kind == "opt_out" else None,
        )
        changes.append(
            {
                "message": str(m.pk),
                "provider_message": m.provider_id,
                "provider_thread": m.thread.provider_id,
                "row": row.model_dump(mode="json"),
            }
        )
    fingerprint = digest(changes)
    if preview_digest is not None:
        if fingerprint != preview_digest:
            raise Denied("history_preview_changed")
        for change in changes:
            row = change["row"]
            ingest_history(user, box.scope, "import:mailbox-" + str(box.pk), [row])
            history = HistoricalContact.objects.get(
                scope=box.scope,
                external_reference=row["external_reference"],
                digest=digest(row),
            )
            msg = CommunicationMessage.objects.get(pk=change["message"])
            if history.prospect_id != msg.thread.contact.prospect_id:
                raise Denied("ambiguous_history_identity")
            msg.history = history
            msg.save(update_fields=["history"])
        event(box, "mailbox_history_reconciled", actor, count=len(changes))
    return {"digest": fingerprint, "changes": changes}
