from uuid import uuid4

from asgiref.sync import sync_to_async
from django.db import transaction
from django.utils import timezone

from apps.agents.limits import Fault
from apps.agents.models import AgentDefinition
from apps.core.controls import Denied, digest, operator
from apps.crm.models import ProofState, Scope
from apps.crm.services import lock
from apps.memory import services as memory

from .contracts import SCOPE, Context
from .models import CommunicationJob, FollowUpTask, Purpose
from .outbound import (
    INTAKE,
    PRICE,
    PRODUCT,
    checks,
    copy_for,
    make_draft,
    personalization,
    quality_review,
)
from .policy import INQUIRIES, current_policy


@transaction.atomic
def queue(
    user,
    phase,
    box,
    *,
    permission=None,
    message=None,
    campaign=None,
    draft=None,
    key=None,
    followup=None,
):
    operator(user, "communications.prepare_draft")
    operator(user, "communications.inspect_mailbox")
    from apps.agents.roles import COMMUNICATION
    from apps.orchestration.services import enqueue

    lock(box.scope)
    if (
        box.scope != Scope.SYNTHETIC
        or box.mode not in {"fake", "mock_gmail"}
        or not box.address.endswith(".invalid")
    ):
        raise Denied("private_mailbox_inference_denied")
    if phase not in COMMUNICATION or any(
        x and x.mailbox_id != box.pk for x in (permission, message, campaign, draft)
    ):
        raise Denied("communication_job_denied")
    if (
        phase in {"sales", "customer_success"}
        and not permission
        or phase == "inbox"
        and (not message or message.direction != "inbound")
        or phase == "communication_qa"
        and not draft
        or phase == "customer_success"
        and (
            permission.purpose != Purpose.INQUIRY
            or not message
            or message.thread_id != permission.thread_id
        )
        or phase == "sales"
        and permission.purpose not in {Purpose.OFFER, Purpose.FOLLOWUP}
    ):
        raise Denied("communication_job_denied")
    spec = COMMUNICATION[phase]
    definition, _ = AgentDefinition.objects.get_or_create(
        role=spec.key, prompt_version=spec.prompt.version, defaults=spec.db_defaults()
    )
    contact = (
        permission.contact
        if permission
        else message.thread.contact
        if message
        else draft.contact
        if draft
        else None
    )
    if (
        contact
        and not box.participants.filter(
            pk=contact.pk, prospect__scope=Scope.SYNTHETIC
        ).exists()
    ):
        raise Denied("participant_scope_denied")
    refs = (
        [
            str(pk)
            for pk in contact.prospect.evidence.filter(
                state=ProofState.VERIFIED,
                source__scope=Scope.SYNTHETIC,
                expires_at__gt=timezone.now(),
            )
            .order_by("pk")
            .values_list("pk", flat=True)[:12]
        ]
        if contact
        else []
    )
    payload = {"phase": phase, "mailbox_id": str(box.pk), "evidence_refs": refs}
    task = enqueue(definition, key or uuid4().hex, payload)
    expected = digest(
        [
            str(getattr(x, "pk", None))
            for x in (box, permission, message, campaign, draft)
        ]
    )
    job, _ = CommunicationJob.objects.get_or_create(
        task=task,
        defaults={
            "mailbox": box,
            "permission": permission,
            "message": message,
            "campaign": campaign,
            "draft": draft,
            "input_digest": expected,
        },
    )
    if job.input_digest != expected:
        raise Denied("job_conflict")
    if followup:
        followup.job = task
        followup.save(update_fields=["job"])
    return job


def trusted(task):
    from apps.agents.roles import COMMUNICATION

    job = (
        CommunicationJob.objects.select_related(
            "task__agent",
            "mailbox",
            "message__thread",
            "permission__contact__prospect",
            "campaign",
            "draft",
        )
        .filter(task=task)
        .first()
    )
    phase = task.payload.get("phase")
    if (
        not job
        or job.mailbox.scope != Scope.SYNTHETIC
        or job.mailbox.mode not in {"fake", "mock_gmail"}
        or not job.mailbox.read_authorized
        or str(job.mailbox_id) != task.payload.get("mailbox_id")
        or task.scope != SCOPE
        or phase not in COMMUNICATION
        or COMMUNICATION[phase].key != task.task_type
        or job.input_digest
        != digest(
            [
                str(getattr(job, k))
                for k in (
                    "mailbox_id",
                    "permission_id",
                    "message_id",
                    "campaign_id",
                    "draft_id",
                )
            ]
        )
    ):
        raise Denied("workflow_denied")
    for related in (job.message, job.permission, job.campaign, job.draft):
        if related and related.mailbox_id != job.mailbox_id:
            raise Denied("workflow_denied")
    return job


def context(task):
    j = trusted(task)
    lock(j.mailbox.scope)
    permission = (
        j.permission if j.permission_id else j.draft.permission if j.draft_id else None
    )
    purpose = permission.purpose if permission else Purpose.INQUIRY
    contact = (
        j.permission.contact
        if j.permission_id
        else j.message.thread.contact
        if j.message_id
        else j.draft.contact
        if j.draft_id
        else None
    )
    facts, history = [], []
    if contact:
        if not j.mailbox.participants.filter(
            pk=contact.pk, prospect__scope=Scope.SYNTHETIC
        ).exists():
            raise Denied("participant_scope_denied")
        facts = [
            str(x.claim) + "=" + str(x.value)[:90]
            for x in contact.prospect.evidence.filter(
                pk__in=task.payload["evidence_refs"],
                state=ProofState.VERIFIED,
                source__scope=Scope.SYNTHETIC,
                expires_at__gt=timezone.now(),
            )[:12]
        ]
        if len(facts) != len(set(task.payload["evidence_refs"])):
            raise Denied("assigned_evidence_changed")
        history = [
            m.direction + " " + m.occurred_at.date().isoformat()
            for m in j.mailbox.communicationmessage_set.filter(
                thread__contact=contact
            ).order_by("-occurred_at")[:4]
        ]
    claims, _ = personalization(contact, purpose, task.payload["evidence_refs"])
    subject, body = (
        (j.draft.subject, j.draft.body)
        if j.draft_id
        else copy_for(purpose, current_policy(j.mailbox), j.message, claims)
    )
    classification = (
        j.message.classification.kind
        if j.message_id and j.message.direction == "inbound"
        else "ambiguous"
    )
    hits = memory.retrieve(SCOPE, memory.Query(limit=3), verified=True)
    return Context(
        objective=j.campaign.objective
        if j.campaign_id
        else "Respond to authorized RebillGuard inquiries",
        hypothesis=j.campaign.hypothesis
        if j.campaign_id
        else "Requested information may prompt a review inquiry.",
        verified_facts=facts,
        permission=permission.basis if permission else "unknown",
        sender=j.mailbox.address,
        recipient=contact.address if contact else "",
        purpose=purpose,
        product=PRODUCT,
        pricing=PRICE,
        history=history,
        personalization=claims,
        subject=subject,
        approved_body=body,
        classification=classification,
        mandatory_checks_pass=bool(j.draft_id and all(checks(j.draft).values())),
        memory_count=len(hits.records),
    )


@sync_to_async
@transaction.atomic
def read_context(args, ctx):
    from apps.orchestration.models import AgentTask

    return context(AgentTask.objects.get(pk=ctx.task_id))


async def recommendation(request, ctx):
    from apps.agents.tools import invoke

    c = await invoke("communication_context", {}, ctx)
    phase = request.data.phase
    if phase in {"sales", "customer_success"}:
        result = {
            "purpose": c.purpose,
            "subject": c.subject,
            "body": c.approved_body,
            "personalization_claims": c.personalization,
            "call_to_action": INTAKE,
            "uncertainties": [],
            "recommended_next_action": "human_review"
            if phase == "customer_success" and c.classification not in INQUIRIES
            else "independent_qa",
        }
    elif phase == "inbox":
        result = {
            "classification": c.classification,
            "next_action": "keep_suppressed"
            if c.classification in {"opt_out", "hard_bounce"}
            else "prepare_response"
            if c.classification in INQUIRIES
            else "review",
        }
    elif phase == "communication_qa":
        result = {
            "verdict": "pass" if c.mandatory_checks_pass else "hold",
            "next_action": "human_review" if c.mandatory_checks_pass else "revise",
        }
    else:
        result = {
            "target_segment": "small_us_freight_brokers_and_3pls",
            "objective": c.objective,
            "channel": "gmail",
            "basis": "documented_opt_in_or_requested_conversation",
            "hypothesis": c.hypothesis,
            "maximum_audience": 5,
            "follow_up_policy": "At most two, at least four Chicago business days apart",
            "success_metrics": ["positive replies", "review interest"],
            "stop_conditions": [
                "opt-out or bounce",
                "relevant reply",
                "uncertain send",
                "stale synchronization",
                "pilot cap",
            ],
        }
    return {
        "task_id": str(ctx.task_id),
        "status": "ok",
        "result": result,
        "evidence_refs": request.data.evidence_refs,
        "uncertainties": [],
        "proposed_actions": [],
    }


def provider_for(task, root):
    from apps.agents.eligibility import eligible
    from apps.agents.governed_provider import GovernedProvider
    from apps.agents.providers import FakeProvider
    from apps.crm.provider import mock_response
    from apps.finance.models import MandateTask
    from apps.finance.services import Binding

    try:
        eligible(task)
    except Denied:
        raise Fault("policy_blocked") from None

    class Local(FakeProvider):
        async def generate(self, request, ctx, observed):
            ctx.spend("turns")
            return await recommendation(request, ctx)

    async def respond(body, request, ctx):
        return mock_response(body, await recommendation(request, ctx))

    assignment = MandateTask.objects.filter(task=task).first()
    if not assignment:
        return Local()
    if not assignment.mandate.account.synthetic:
        raise Fault("policy_blocked")
    return GovernedProvider(
        Binding(
            task.pk,
            task.attempts,
            root,
            task.lease_token,
            synthetic=True,
            standing=True,
        ),
        fixture=respond,
    )


def commit_result(task, role, envelope):
    j = trusted(task)
    lock(j.mailbox.scope)
    phase = task.payload["phase"]
    if phase in {"sales", "customer_success"}:
        follow = FollowUpTask.objects.filter(job=task).first()
        if (
            phase == "customer_success"
            and envelope.result.recommended_next_action == "human_review"
        ):
            return
        claimed, refs = personalization(
            j.permission.contact, j.permission.purpose, task.payload["evidence_refs"]
        )
        if (
            envelope.result.purpose != j.permission.purpose
            or envelope.result.personalization_claims != claimed
            or not set(refs) <= set(envelope.evidence_refs)
            or envelope.result.recommended_next_action != "independent_qa"
        ):
            raise Denied("unverified_content")
        draft = make_draft(
            "service:" + role.key,
            j.permission,
            campaign=j.campaign,
            parent=j.message,
            followup=follow,
            content=(envelope.result.subject, envelope.result.body),
        )
        # A result pointer is separate from the immutable input binding.
        CommunicationJob.objects.filter(pk=j.pk).update(result_draft=draft)
    elif phase == "communication_qa":
        quality_review(j.draft)
    elif (
        phase == "inbox"
        and envelope.result.classification != j.message.classification.kind
    ):
        raise Denied("classification_override_denied")
