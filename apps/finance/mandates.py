"""Owner mandates and their append-only lifecycle. The account lock serializes changes with dispatch."""

from datetime import UTC, timedelta
from decimal import Decimal
from typing import Annotated, Literal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from pydantic import Field

from apps.agents.eligibility import STANDING_WORKFLOWS, eligible
from apps.agents.registry import Schema
from apps.agents.roles import STANDING
from apps.core.controls import Denied, digest, event, operator
from apps.core.models import BusinessObjective
from apps.crm.models import Scope
from apps.governance import services as policy
from apps.orchestration.services import enqueue

from .models import BudgetAccount, MandateClosure, MandateTask, StandingMandate

INFERENCE = "https://api.openai.com/v1/responses"
COUNT = INFERENCE + "/input_tokens"
OPERATIONS = {INFERENCE: "provider.responses", COUNT: "provider.input_tokens"}
Amount = Annotated[
    Decimal, Field(gt=0, le=1000000, decimal_places=10, allow_inf_nan=False)
]


class Terms(Schema):
    single_smoke: bool = Field(default=False, strict=True)
    workflows: list[str] = Field(min_length=1, max_length=8)
    roles: dict[str, list[int]]
    provider: Literal["openai"]
    models: list[Literal["gpt-6-luna", "gpt-6.2-sol"]] = Field(
        min_length=1, max_length=2
    )
    efforts: list[Literal["low", "medium"]] = Field(min_length=1, max_length=2)
    capabilities: list[Literal["structured", "functions", "coordination"]] = Field(
        min_length=1, max_length=3
    )
    classifications: list[Literal["synthetic", "approved_public_business"]] = Field(
        min_length=1, max_length=2
    )
    destinations: list[
        Literal[
            "https://api.openai.com/v1/responses",
            "https://api.openai.com/v1/responses/input_tokens",
        ]
    ] = Field(min_length=1, max_length=2)
    max_input: int = Field(strict=True, gt=0, le=16384)
    max_output: int = Field(strict=True, gt=0, le=2048)
    requests_per_task: int = Field(strict=True, gt=0, le=64)
    counts_per_minute: int = Field(strict=True, gt=0, le=1000)
    routine_task: Amount
    advanced_task: Amount
    daily: Amount
    monthly: Amount
    aggregate: Amount
    premium: Literal["separate_approval"]


def pilot_terms():
    return Terms(
        workflows=[STANDING.key],
        roles={STANDING.key: [STANDING.version]},
        provider="openai",
        models=["gpt-6-luna", "gpt-6.2-sol"],
        efforts=["low", "medium"],
        capabilities=["structured", "functions"],
        classifications=["synthetic", "approved_public_business"],
        destinations=[COUNT, INFERENCE],
        max_input=8192,
        max_output=512,
        requests_per_task=8,
        counts_per_minute=60,
        routine_task="0.10",
        advanced_task="0.50",
        daily="2",
        monthly="20",
        aggregate="20",
        premium="separate_approval",
    )


def smoke_terms(allocation):
    amount = Decimal(allocation)
    if not amount.is_finite() or not 0 < amount <= Decimal("0.25"):
        raise Denied("smoke_allocation_denied")
    return Terms.model_validate(
        {
            **pilot_terms().model_dump(),
            "single_smoke": True,
            "models": ["gpt-6-luna"],
            "efforts": ["low"],
            "classifications": ["synthetic"],
            "requests_per_task": 2,
            **{
                k: amount
                for k in (
                    "routine_task",
                    "advanced_task",
                    "daily",
                    "monthly",
                    "aggregate",
                )
            },
        }
    )


def close_smoke(task):
    assignment = MandateTask.objects.filter(
        task=task, mandate__terms__single_smoke=True
    ).first()
    if not assignment:
        return False
    MandateClosure.objects.get_or_create(
        mandate=assignment.mandate,
        defaults={"reason": "revoked", "actor": "service:smoke-complete"},
    )
    return True


def mandate_digest(m):
    return digest(
        [
            str(m.pk),
            str(m.account_id),
            str(m.policy_id),
            m.version,
            str(m.supersedes_id),
            m.owner,
            *[
                d.astimezone(UTC).isoformat()
                for d in (m.approved_at, m.effective_at, m.expires_at)
            ],
            m.terms,
        ]
    )


def state(m, now):
    closure = MandateClosure.objects.filter(mandate=m).first()
    if closure:
        return closure.reason
    if now >= m.expires_at:
        return "expired"
    return "active" if now >= m.effective_at else "scheduled"


def permits(current, endpoint):
    op = OPERATIONS[endpoint]
    return (
        current
        and op in current.rules.get("standing", [])
        and op not in current.rules["deny"]
    )


def owner(user, account):
    actor = operator(user, "finance.manage_mandate", synthetic=account.synthetic)
    if not account.synthetic:
        operator(user, "finance.authorize_capital")
        if actor != account.authorized_by:
            raise Denied("owner_required")
    return actor


@transaction.atomic
def activate(
    user, account, policy_version, terms, *, effective_at, expires_at, replaces=None
):
    from .services import owner_balance

    current = policy.active(policy_version.scope, account.synthetic)
    objective = (
        None
        if account.synthetic
        else BusinessObjective.objects.select_for_update()
        .filter(key="original-target")
        .first()
    )
    account = BudgetAccount.objects.select_for_update().get(pk=account.pk)
    actor = owner(user, account)
    now = timezone.now()
    data = Terms.model_validate(
        terms.model_dump() if isinstance(terms, Terms) else terms
    )
    if data.single_smoke and (
        data != smoke_terms(data.aggregate)
        or timezone.is_naive(effective_at)
        or timezone.is_naive(expires_at)
        or expires_at > effective_at + timedelta(hours=24)
        or expires_at > now + timedelta(hours=24)
        or expires_at > account.expires_at
    ):
        raise Denied("smoke_limits_denied")
    workflows = {
        w.root.key: w
        for w in STANDING_WORKFLOWS.values()
        if w.scope == policy_version.scope
    }
    if set(data.workflows) - workflows.keys() or any(
        (workflows[name].classification == "synthetic") != account.synthetic
        for name in data.workflows
        if current and current.scope in Scope.values
    ):
        raise Denied("workflow_denied")
    versions = {}
    for name in data.workflows:
        for role in workflows[name].roles:
            versions.setdefault(role.key, set()).add(role.version)
        if workflows[name].root.version not in data.roles.get(name, []):
            raise Denied("workflow_denied")
    if any(
        not values or not set(values) <= versions.get(key, set())
        for key, values in data.roles.items()
    ):
        raise Denied("workflow_denied")
    if (
        not current
        or (account.synthetic and account.scope != current.scope)
        or current.pk != policy_version.pk
        or not all(permits(current, e) for e in (COUNT, INFERENCE))
        or not account.active
        or account.incident
        or timezone.is_naive(effective_at)
        or timezone.is_naive(expires_at)
        or expires_at <= max(effective_at, now)
        or expires_at > account.expires_at
        or any(
            getattr(data, k) > getattr(account, k)
            for k in ("daily", "monthly", "routine_task", "advanced_task")
        )
        or data.aggregate > account.capital
    ):
        raise Denied("mandate_denied")
    if not account.synthetic and (
        not objective
        or account.objective_id != objective.pk
        or account.capital > owner_balance(objective, now)
        or expires_at.astimezone(UTC).date() > objective.period_end
    ):
        raise Denied("missing_authority")
    prior = account.mandates.order_by("-version").first()
    if (prior.pk if prior else None) != replaces:
        raise Denied("mandate_version_conflict")
    if prior and not MandateClosure.objects.filter(mandate=prior).exists():
        closure = MandateClosure.objects.create(
            mandate=prior, reason="superseded", actor=actor
        )
        event(closure, "mandate_superseded", actor)
    m = StandingMandate(
        account=account,
        policy=current,
        version=prior.version + 1 if prior else 1,
        supersedes=prior,
        approved_at=now,
        effective_at=effective_at,
        expires_at=expires_at,
        owner=actor,
        terms=data.model_dump(mode="json"),
    )
    m.content_digest = mandate_digest(m)
    m.save()
    event(m, "mandate_activated", actor, version=m.version)
    return m


@transaction.atomic
def revoke(user, mandate):
    account = BudgetAccount.objects.select_for_update().get(pk=mandate.account_id)
    actor = owner(user, account)
    end, created = MandateClosure.objects.get_or_create(
        mandate=mandate, defaults={"reason": "revoked", "actor": actor}
    )
    if end.reason != "revoked":
        raise Denied("mandate_obsolete")
    if created:
        event(end, "mandate_revoked", actor)


@transaction.atomic
def assign(mandate, definition, key, payload):
    mandate = StandingMandate.objects.get(pk=mandate.pk)
    if mandate.terms.get("single_smoke"):
        BudgetAccount.objects.select_for_update().get(pk=mandate.account_id)
        if (
            key != "smoke-" + str(mandate.pk)
            or definition.role != STANDING.key
            or definition.prompt_version != STANDING.prompt.version
            or payload != {}
        ):
            raise Denied("single_smoke_assignment")
        existing = MandateTask.objects.filter(mandate=mandate).first()
        if existing:
            return existing.task
        if state(mandate, timezone.now()) != "active":
            raise Denied("mandate_inactive")
    task = enqueue(definition, key, payload)
    eligible(task, assigned=False)
    if mandate.policy.scope != task.scope:
        raise Denied("scope_denied")
    assignment, _ = MandateTask.objects.get_or_create(
        task=task, defaults={"mandate": mandate}
    )
    if assignment.mandate_id != mandate.pk:
        raise Denied("assignment_conflict")
    return task


def authorized(context, identity, body):
    from apps.agents.routing import CAPABILITIES

    task = context.task
    assignment = MandateTask.objects.select_related("mandate").filter(task=task).first()
    m = assignment.mandate if assignment else None
    if (
        not m
        or m.account_id != context.account.pk
        or m.policy_id != context.current.pk
        or m.content_digest != mandate_digest(m)
        or state(m, timezone.now()) != "active"
    ):
        raise Denied("mandate_inactive")
    terms = Terms.model_validate(m.terms)
    if terms.single_smoke and not context.account.synthetic and not settings.RAOS_PILOT:
        raise Denied("pilot_configuration")
    if settings.RAOS_PILOT and (
        not terms.single_smoke
        or terms != smoke_terms(terms.aggregate)
        or task.key != "smoke-" + str(m.pk)
        or task.payload != STANDING.input_schema().model_dump(mode="json")
    ):
        raise Denied("pilot_mandate_required")
    w = eligible(task)
    model = context.model
    effort, features = CAPABILITIES[model]
    needs = {"structured"}
    if context.spec.tools:
        needs.add("functions")
    if context.spec.delegates:
        needs.add("coordination")
    if not all(
        permits(context.current, e) and e in terms.destinations
        for e in (COUNT, INFERENCE)
    ):
        raise Denied("endpoint_denied")
    if (
        task.task_type not in terms.workflows
        or context.spec.version not in terms.roles.get(identity.role, [])
        or model not in terms.models
        or effort not in terms.efforts
        or w.classification not in terms.classifications
        or not needs <= set(terms.capabilities)
        or not needs <= features
        or body["max_output_tokens"] > terms.max_output
    ):
        raise Denied("mandate_scope_denied")
    return m, terms
