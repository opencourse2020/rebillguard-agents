"""Offline demonstration. Synthetic time is used only to exercise the inactive pilot window."""

from datetime import timedelta
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone

from apps.core.controls import Denied, digest
from apps.finance import mandates
from apps.finance.models import BudgetAccount, ProviderRequest
from apps.finance.services import EXAMPLES, authorize
from apps.governance import services as governance

from . import fixtures, outbound, policy, scheduling, workflow
from .gmail import MockGmailMailbox
from .metrics import metrics
from .models import (
    CommunicationJob,
    CommunicationMessage,
    MailboxConnection,
    MockProviderReceipt,
    OutboundExecution,
    Purpose,
)
from .sync import reconcile_history, synchronize


def box_for(key):
    return MailboxConnection.objects.get(
        address="owner@" + digest(key)[:10] + ".example.invalid",
        scope="synthetic-prospecting",
        mode="mock_gmail",
    )


def grant(owner, box, contact, purpose, thread=None):
    return policy.verify_permission(
        owner,
        box,
        contact,
        purpose=purpose,
        basis="requested_conversation" if thread else "explicit_opt_in",
        reference="fixture:recorded-request-" + str(contact.pk),
        expires_at=timezone.now() + timedelta(days=21),
        thread=thread,
    )


@transaction.atomic
def start(key):
    from apps.agents.roles import COMMUNICATION

    if MailboxConnection.objects.filter(
        address="owner@" + digest(key)[:10] + ".example.invalid"
    ).exists():
        return box_for(key)
    owner, _, box, campaign, contacts = fixtures.setup(key)
    rows = fixtures.conversations(box, contacts)
    api = MockGmailMailbox(box, rows[:5])
    synchronize(owner, box, api)
    api.fixture.items.extend(rows[5:])
    synchronize(owner, box, api)
    preview = reconcile_history(owner, box)
    reconcile_history(owner, box, preview_digest=preview["digest"])
    for i in (10, 12, 13):
        policy.enroll(owner, campaign, contacts[i])
    sales = grant(owner, box, contacts[12], Purpose.OFFER)
    question = CommunicationMessage.objects.get(mailbox=box, provider_id="m1")
    inquiry = grant(owner, box, contacts[1], Purpose.INQUIRY, question.thread)
    workflow.queue(owner, "sales", box, permission=sales, campaign=campaign)
    workflow.queue(owner, "customer_success", box, permission=inquiry, message=question)
    workflow.queue(
        owner,
        "inbox",
        box,
        message=CommunicationMessage.objects.get(mailbox=box, provider_id="m11"),
    )
    job = workflow.queue(owner, "campaign_manager", box, campaign=campaign)
    # Exercise the existing counted mock gateway under a synthetic standing mandate.
    account = BudgetAccount.objects.filter(
        scope=governance.MAIL_SCOPE, synthetic=True
    ).first()
    if not account:
        account = authorize(
            owner,
            governance.MAIL_SCOPE,
            True,
            EXAMPLES,
            expires_at=timezone.now() + timedelta(days=31),
        )
    mandate = account.mandates.order_by("-version").first()
    if not mandate or mandates.state(mandate, timezone.now()) != "active":
        spec = COMMUNICATION["campaign_manager"]
        terms = mandates.pilot_terms().model_copy(
            update={
                "workflows": [spec.key],
                "roles": {spec.key: [spec.version]},
                "classifications": ["synthetic"],
            }
        )
        mandate = mandates.activate(
            owner,
            account,
            fixtures.governance_policy(owner),
            terms,
            effective_at=timezone.now(),
            expires_at=min(timezone.now() + timedelta(days=30), account.expires_at),
            replaces=mandate.pk if mandate else None,
        )
    mandates.assign(mandate, job.task.agent, job.task.key, job.task.payload)
    return box


def queue_qa(key):
    box = box_for(key)
    owner = fixtures.person("operator", fixtures.PERMS)
    for d in box.messagedraft_set.order_by("pk"):
        workflow.queue(owner, "communication_qa", box, draft=d, key="qa-" + str(d.pk))
    return box


def exercise(key):
    box = box_for(key)
    owner = fixtures.person("operator", fixtures.PERMS)
    reviewer = fixtures.person("reviewer", ())
    campaign = box.campaign_set.get()
    contacts = sorted(
        box.participants.all(), key=lambda c: int(c.prospect.domain.split(".")[0][1:])
    )
    if OutboundExecution.objects.filter(mailbox=box).exists():
        return report(key)
    api = MockGmailMailbox(box, fixtures.conversations(box, contacts))
    # Simulate opening hours only. Release authority and accounting retain their actual chronology.
    now = timezone.now().astimezone(policy.CENTRAL)
    while now.weekday() >= 5:
        now += timedelta(days=1)
    sample = now.replace(hour=11, minute=10, second=0, microsecond=0)
    with patch.object(policy, "sending_window_clock", return_value=sample):
        api.fixture.minimum = len(api.fixture.items) + 2
        api.fixture.items.extend(
            [fixtures.item(box, contacts[0], "extra", body="Tell me more")]
        )
        synchronize(owner, box, api)
        api.fixture.minimum = 0
        drafts = list(box.messagedraft_set.order_by("purpose"))
        for d in drafts:
            review = d.messagereview_set.get(passed=True)
            e = outbound.submit(owner, d, review)
            outbound.approve(reviewer, e)
            accepted = outbound.dispatch(owner, e, api)
            if d.purpose == Purpose.OFFER:
                follow = scheduling.schedule(owner, accepted)
                api.fixture.items.append(
                    fixtures.item(
                        box,
                        d.contact,
                        "reply",
                        thread=accepted.provider_thread,
                        body="Yes please, I am interested.",
                        at=timezone.now() + timedelta(seconds=1),
                    )
                )
                synchronize(owner, box, api)
                follow.refresh_from_db()
                assert follow.state == "cancelled"
        # No permission exists for the other research-ready enrollment.
        assert not contacts[13].contactpermission_set.exists()
        try:
            policy.verify_permission(
                owner,
                box,
                contacts[13],
                purpose=Purpose.OFFER,
                basis="published_address",
                reference="fixture:published",
                expires_at=timezone.now() + timedelta(days=1),
            )
        except Denied:
            pass
        else:
            raise AssertionError("unknown permission admitted")
        p = grant(owner, box, contacts[10], Purpose.OFFER)
        d = outbound.create_draft(owner, p, campaign=campaign)
        e = outbound.submit(owner, d, outbound.quality_review(d))
        outbound.approve(reviewer, e)
        token = outbound.reserve(e)
        outbound.interrupted(e, token)  # provably before handoff
        token = outbound.reserve(e)
        wire = outbound.begin(e, token, api)
        api.send(wire)
        outbound.interrupted(e, token)  # post-handoff, local receipt unavailable
        assert outbound.reconcile_send(owner, e, api).state == "provider_accepted"
    return report(key)


def report(key):
    box = box_for(key)
    user = fixtures.person("operator", fixtures.PERMS)
    jobs = CommunicationJob.objects.filter(mailbox=box)
    requests = ProviderRequest.objects.filter(task__communication_job__mailbox=box)
    return {
        "mailbox": str(box.pk),
        "conversations": box.communicationthread_set.count(),
        "messages": box.communicationmessage_set.count(),
        "sync_status": box.cursor.status,
        "cursor": box.cursor.history_id,
        "jobs": list(
            jobs.order_by("created_at").values_list("task__task_type", "task__state")
        ),
        "classifications": list(
            box.communicationmessage_set.filter(classification__isnull=False)
            .order_by("provider_id")
            .values_list("classification__kind", flat=True)
        ),
        "historical_records": box.communicationmessage_set.filter(
            history__isnull=False
        ).count(),
        "mock_receipts": MockProviderReceipt.objects.filter(mailbox=box).count(),
        "uncertain_events": box.outboundexecution_set.filter(events__state="uncertain")
        .distinct()
        .count(),
        "cancelled_followups": box.outboundexecution_set.filter(
            followuptask__state="cancelled"
        ).count(),
        "mock_model_requests": requests.filter(provider="openai_mock").count(),
        "real_model_requests": requests.filter(provider="openai").count(),
        "actual_spend_usd": "0.00",
        "real_mailbox_calls": 0,
        "actual_emails_sent": 0,
        "metrics": metrics(user, box),
    }
