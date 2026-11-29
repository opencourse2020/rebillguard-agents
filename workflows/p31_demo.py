"""Owner-side local demonstration fixtures. Every assignment is pinned to synthetic authority."""

from datetime import timedelta
from time import sleep

from asgiref.sync import async_to_sync
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.agents.models import AgentDefinition
from apps.agents.roles import STANDING, STANDING_SCOPE
from apps.agents.token_counter import OpenAIInputCounter
from apps.core.controls import Denied, event
from apps.core.models import AuditEvent
from apps.finance import mandates
from apps.finance import services as finance
from apps.finance.models import (
    BudgetAccount,
    CountAttempt,
    MandateTask,
    ProviderRequest,
)
from apps.governance import services as policy
from apps.governance.models import ActionProposal, ActivePolicy
from apps.orchestration.models import AgentTask
from apps.orchestration.services import claim, finish

from .p3_demo import fixture_operator


@transaction.atomic
def setup():
    user = fixture_operator()
    definition, _ = AgentDefinition.objects.get_or_create(
        role=STANDING.key,
        prompt_version=STANDING.prompt.version,
        defaults=STANDING.db_defaults(),
    )
    pointer = ActivePolicy.objects.filter(scope=STANDING_SCOPE, synthetic=True).first()
    if pointer:
        current = pointer.policy
    else:
        current = policy.activate(
            user,
            policy.draft(
                user,
                STANDING_SCOPE,
                True,
                1,
                {
                    "allow": [],
                    "deny": ["commercial_email.send"],
                    "standing": list(mandates.OPERATIONS.values()),
                    "require_approval": [],
                    "max_action_usd": "0.50",
                },
            ),
        )
    account = BudgetAccount.objects.filter(scope=STANDING_SCOPE, synthetic=True).first()
    if not account:
        account = finance.authorize(
            user,
            STANDING_SCOPE,
            True,
            {**finance.EXAMPLES, "capital": "20", "monthly": "20"},
            expires_at=timezone.now() + timedelta(days=31),
        )
    return user, definition, account, current


def activate_demo(user, account, current, *, terms=None, expires_at=None):
    prior = account.mandates.order_by("-version").first()
    if prior and prior.owner != f"user:{user.pk}":
        raise Denied("fixture_owner_required")
    return mandates.activate(
        user,
        account,
        current,
        terms or mandates.pilot_terms().model_copy(update={"requests_per_task": 2}),
        effective_at=timezone.now(),
        expires_at=expires_at
        or min(account.expires_at, timezone.now() + timedelta(days=30)),
        replaces=prior.pk if prior else None,
    )


@transaction.atomic
def start(key):
    user, definition, account, current = setup()
    account = BudgetAccount.objects.select_for_update().get(pk=account.pk)
    existing = MandateTask.objects.filter(
        task__scope=STANDING_SCOPE, task__key=key + "-a"
    ).first()
    if existing:
        return existing.mandate
    prior = account.mandates.order_by("-version").first()
    m = (
        prior
        if prior and mandates.state(prior, timezone.now()) == "active"
        else activate_demo(user, account, current)
    )
    for suffix in ("-a", "-b"):
        mandates.assign(m, definition, key + suffix, {})
    return m


@transaction.atomic
def claimed(mandate, definition, key):
    task = claim(mandates.assign(mandate, definition, key, {}).pk)
    if not task:
        raise Denied("fixture_task_unavailable")
    root = task.runs.get(parent=None, attempt=task.attempts)
    return finance.Binding(
        task.pk, task.attempts, root.pk, task.lease_token, synthetic=True, standing=True
    )


def sample(binding, sequence=1):
    identity = finance.Identity(
        binding.root_id, None, sequence, STANDING.key, "routine"
    )
    wire = {
        "model": "gpt-6-luna",
        "store": False,
        "service_tier": "default",
        "instructions": STANDING.prompt.instructions,
        "input": "Synthetic rebill fixture.",
        "reasoning": {"effort": "low"},
        "max_output_tokens": 64,
    }
    return identity, wire


def counted(binding, identity, wire):
    return async_to_sync(OpenAIInputCounter().certify)(binding, identity, wire, 5)


def status(key):
    tasks = AgentTask.objects.filter(
        scope=STANDING_SCOPE, key__in=[key + "-a", key + "-b"]
    ).order_by("key")
    requests = ProviderRequest.objects.filter(task__in=tasks)
    hold = ProviderRequest.objects.filter(
        task__scope=STANDING_SCOPE, task__key=key + "-loss", state="uncertain"
    )
    anchors = MandateTask.objects.filter(task__in=tasks)
    return {
        "tasks": list(tasks.values_list("state", flat=True)),
        "mandates": list(
            anchors.order_by("mandate__version")
            .values_list("mandate__version", flat=True)
            .distinct()
        ),
        "counted": CountAttempt.objects.filter(
            task__in=tasks, tokencountevidence__isnull=False
        ).count(),
        "decisions": requests.filter(standing_decision__isnull=False).count(),
        "settled": requests.filter(state="estimated").count(),
        "synthetic_estimate_usd": str(
            requests.aggregate(cost=Sum("cost"))["cost"] or 0
        ),
        "individual_proposals": ActionProposal.objects.filter(task__in=tasks).count(),
        "uncertain_holds": hold.count(),
        "held_usd": str(hold.aggregate(v=Sum("reserved"))["v"] or 0),
        "denials": list(
            AuditEvent.objects.filter(
                object_id__in=tasks.values("id"), operation="standing_demo_denied"
            )
            .order_by("created_at")
            .values_list("metadata__case", flat=True)
        ),
        "real_provider_requests": ProviderRequest.objects.filter(
            account__synthetic=False
        ).count(),
        "real_counts": CountAttempt.objects.filter(
            mandate__account__synthetic=False
        ).count(),
    }


def exercise(key):
    user, definition, account, current = setup()
    task = AgentTask.objects.get(scope=STANDING_SCOPE, key=key + "-a")
    if AuditEvent.objects.filter(
        object_id=task.pk, operation="standing_demo_complete"
    ).exists():
        return status(key)
    if status(key)["tasks"] != ["succeeded", "succeeded"]:
        raise Denied("wait_for_tasks")
    mandate = task.standing_assignment.mandate
    if (
        mandate.owner != f"user:{user.pk}"
        or mandate != account.mandates.order_by("-version").first()
    ):
        raise Denied("fixture_owner_required")

    def rejection(case, expected, call):
        try:
            call()
        except Denied as exc:
            if str(exc) != expected:
                raise
            event(task, "standing_demo_denied", case=case, code=expected)
        else:
            raise RuntimeError("fixture_expected_denial")

    b = claimed(mandate, definition, key + "-loss")
    i, wire = sample(b)
    rejection(
        "model",
        "unsupported_request",
        lambda: counted(b, i, {**wire, "model": "gpt-6.2-astra"}),
    )
    evidence = counted(b, i, wire)
    receipt = finance.reserve(b, i, wire, evidence_id=evidence)
    finance.mark_dispatch(b, i, wire, receipt, evidence_id=evidence)
    finance.interrupted(receipt.request_id)
    for seq in range(2, mandate.terms["requests_per_task"] + 1):
        i, wire = sample(b, seq)
        counted(b, i, wire)
    i, wire = sample(b, mandate.terms["requests_per_task"] + 1)
    rejection("task_limit", "request_limit", lambda: counted(b, i, wire))
    finish(b.task_id, b.lease, error="policy_blocked")
    restricted = activate_demo(
        user,
        account,
        current,
        terms=mandates.pilot_terms().model_copy(
            update={"classifications": ["approved_public_business"]}
        ),
    )
    b = claimed(restricted, definition, key + "-class")
    rejection("classification", "mandate_scope_denied", lambda: counted(b, *sample(b)))
    finish(b.task_id, b.lease, error="policy_blocked")
    short = activate_demo(
        user, account, current, expires_at=timezone.now() + timedelta(seconds=2)
    )
    b = claimed(short, definition, key + "-expiry")
    sleep(max(0, (short.expires_at - timezone.now()).total_seconds()))
    rejection("expiration", "mandate_inactive", lambda: counted(b, *sample(b)))
    finish(b.task_id, b.lease, error="policy_blocked")
    last = activate_demo(user, account, current)
    b = claimed(last, definition, key + "-revoke")
    mandates.revoke(user, last)
    rejection("revocation", "mandate_inactive", lambda: counted(b, *sample(b)))
    finish(b.task_id, b.lease, error="policy_blocked")
    event(task, "standing_demo_complete")
    return status(key)
