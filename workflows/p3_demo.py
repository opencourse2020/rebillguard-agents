"""Trusted local fixture setup. All grants, decisions and requests here are synthetic."""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.agents.models import AgentDefinition
from apps.agents.roles import GOVERNED, SCOPE
from apps.core.controls import Denied, event
from apps.finance import services as finance
from apps.finance.models import BudgetAccount, ProviderRequest
from apps.governance import services as governance
from apps.governance.models import ActionProposal, ActivePolicy
from apps.memory import services as memory
from apps.orchestration.models import AgentTask
from apps.orchestration.services import claim, enqueue, finish

from .demo_executive import seed_executive
from .demo_prospect_review import seed


@transaction.atomic
def fixture_operator():
    User = get_user_model()
    user, created = User.objects.get_or_create(
        username="raos-offline-p3-fixture", defaults={"is_staff": True}
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=["password"])
        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="governance", codename="simulate_demo"
            )
        )
    if (
        user.has_usable_password()
        or user.is_superuser
        or not user.has_perm("governance.simulate_demo")
    ):
        raise Denied("fixture_identity_conflict")
    return user


@transaction.atomic
def setup():
    user = fixture_operator()
    seed()
    seed_executive()
    role, _ = AgentDefinition.objects.get_or_create(
        role=GOVERNED.key,
        prompt_version=GOVERNED.prompt.version,
        defaults=GOVERNED.db_defaults(),
    )
    if not ActivePolicy.objects.filter(scope=SCOPE, synthetic=True).exists():
        actions = [governance.SIMULATE, governance.RECORD]
        p = governance.draft(
            user,
            SCOPE,
            True,
            1,
            {
                "allow": actions,
                "deny": ["commercial_email.send"],
                "require_approval": actions,
                "max_action_usd": "0.50",
            },
        )
        governance.activate(user, p)
    if not BudgetAccount.objects.filter(scope=SCOPE, synthetic=True).exists():
        finance.authorize(
            user,
            SCOPE,
            True,
            finance.EXAMPLES,
            expires_at=timezone.now() + timedelta(days=7),
        )
    data = {"text": "Verified synthetic LTL rebill fixture."}
    src = memory.register_source(user, SCOPE, "synthetic-rebill", data)
    memory.write(
        SCOPE,
        {
            "key": "ltl-rebill",
            "category": "knowledge",
            "kind": "fact",
            "content": data,
            "evidence": [{"id": src.pk, "digest": src.content_hash}],
        },
        user=user,
        verify=True,
    )
    return role, user


@transaction.atomic
def start(key, *, ceiling="0.10"):
    role, user = setup()
    task = enqueue(role, key, {"complexity": "routine", "propose_email": True})
    if not task.actionproposal_set.filter(key="fixture-budget").exists():
        grant = governance.propose(
            task,
            governance.SIMULATE,
            {"max_usd": ceiling},
            key="fixture-budget",
            proposer="service:demo",
            reason="mock_provider_fixture",
        )
        governance.review(user, grant, "approve")
    return task


def binding(task):
    root = task.runs.get(parent=None, attempt=task.attempts)
    return finance.Binding(task.pk, task.attempts, root.pk, task.lease_token)


def fixture_request(bind, sequence=1, tier="default"):
    return finance.Identity(bind.root_id, None, sequence, GOVERNED.key, tier), {
        "model": finance.MODELS[tier],
        "store": False,
        "service_tier": "default",
        "reasoning": {"effort": "high" if tier == "escalation" else "medium"},
        "input": "Synthetic interruption fixture.",
        "instructions": "Synthetic text only.",
        "max_output_tokens": 64,
    }


@transaction.atomic
def prepare_interruption(key):
    task = start(key, ceiling="0.05")
    return claim(task.pk)


def exercise(key):
    user = fixture_operator()
    task = AgentTask.objects.get(key=key, scope=SCOPE, task_type=GOVERNED.key)
    for verb in ("approve", "reject"):
        p = governance.propose(
            task,
            governance.RECORD,
            {"label": "demo-" + verb},
            key="record-" + verb,
            proposer="agent:executive",
            reason="fixture_decision",
        )
        if p.state == "pending":
            p = governance.review(user, p, verb)
        if p.state == "approved":
            governance.execute_synthetic(user, p)
    interrupted = prepare_interruption(key + "-uncertain")
    if interrupted:
        bind = binding(interrupted)
        identity, wire = fixture_request(bind)
        receipt = finance.reserve(bind, identity, wire)
        finance.mark_dispatch(bind, identity, wire, receipt)
        # The fixture loses the response after acceptance. Keep its full possible charge.
        finance.interrupted(receipt.request_id)
        try:
            identity, wire = fixture_request(bind, sequence=2)
            finance.reserve(bind, identity, wire)
        except Denied as exc:
            if str(exc) != "budget_exceeded":
                raise
            event(
                interrupted, "overspend_denied", correlation=interrupted.correlation_id
            )
        else:
            raise RuntimeError("overspend allowed")
        finish(interrupted.pk, interrupted.lease_token, error="policy_blocked")
    return status(key)


def status(key):
    from apps.core.models import AuditEvent

    task = AgentTask.objects.get(key=key, scope=SCOPE, task_type=GOVERNED.key)
    charges = ProviderRequest.objects.filter(task=task, account__synthetic=True)
    uncertain = ProviderRequest.objects.filter(
        task__key=key + "-uncertain", account__synthetic=True, state="uncertain"
    )
    return {
        "task": str(task.pk),
        "state": task.state,
        "attempt": task.attempts,
        "runs": list(
            task.runs.order_by("started_at").values_list("role", "execution_status")
        ),
        "settled_requests": charges.filter(state="estimated").count(),
        "invocations": charges.values("invocation").distinct().count(),
        "estimated_synthetic_usd": str(charges.aggregate(v=Sum("cost"))["v"] or 0),
        "decisions": list(
            ActionProposal.objects.filter(task=task)
            .order_by("key")
            .values_list("action", "state")
        ),
        "uncertain_holds": uncertain.count(),
        "held_synthetic_usd": str(uncertain.aggregate(v=Sum("reserved"))["v"] or 0),
        "overspend_denied": AuditEvent.objects.filter(
            object_id__in=uncertain.values("task_id"), operation="overspend_denied"
        ).exists(),
        "real_requests": ProviderRequest.objects.filter(
            account__synthetic=False
        ).count(),
    }
