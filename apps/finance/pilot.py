"""Owner-operated, single-use local activation using the standing financial gateway."""

import os
import re
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.agents.eligibility import STANDING_WORKFLOWS
from apps.agents.models import AgentDefinition
from apps.agents.provider_transport import protected_key
from apps.agents.roles import STANDING, STANDING_SCOPE, resolve
from apps.agents.routing import route
from apps.core.controls import Denied, event, operator
from apps.core.models import AuditEvent, BusinessObjective
from apps.governance import services as policy
from apps.orchestration.watchdog import heartbeats
from config.celery import app

from . import counting, mandates
from . import services as finance
from .models import (
    BudgetAccount,
    CountAttempt,
    MandateTask,
    ProviderRequest,
    TokenCountEvidence,
)


def build_identity():
    revision = os.getenv("RAOS_BUILD_REVISION", "")
    image = os.getenv("RAOS_IMAGE_ID", "")
    if not re.fullmatch("[a-f0-9]{40}", revision) or not re.fullmatch(
        "sha256:[a-f0-9]{64}", image
    ):
        raise Denied("unverified_build")
    return {"revision": revision, "image": image}


def check_task_build(task):
    if not AuditEvent.objects.filter(
        object_id=task.pk, operation="pilot_build", metadata=build_identity()
    ).exists():
        raise Denied("pilot_build_changed")


def configuration():
    if not (
        settings.RAOS_PILOT
        and settings.RAOS_STANDING_LIVE
        and not any(
            (
                settings.RAOS_LIVE,
                settings.GMAIL_READ_ENABLED,
                settings.GMAIL_SEND_ENABLED,
                settings.RAOS_RESEARCH_LIVE,
                settings.RAOS_COMMERCIAL_LIVE,
            )
        )
        and os.getenv("RAOS_EXTERNAL_ACTIONS") == "disabled"
    ):
        raise Denied("pilot_configuration")
    build_identity()
    model = route(STANDING, "routine")
    workflow = STANDING_WORKFLOWS.get((STANDING.key, STANDING.prompt.version))
    if (
        (model.model, model.effort) != ("gpt-6-luna", "low")
        or not workflow
        or workflow.root != STANDING
        or workflow.classification != "synthetic"
        or workflow.scope != STANDING_SCOPE
    ):
        raise Denied("pilot_workflow")
    table = finance.pricing(timezone.now().date())
    rates = table.models.get(model.model)
    if (
        table.version != "standard-text-2026-11-29"
        or not rates
        or not (
            rates.input
            and rates.output
            and rates.cached is not None
            and rates.cached <= rates.input
        )
    ):
        raise Denied("pricing_unknown")
    if counting.tariff(False) != counting.REVIEWED_COUNT_TARIFF:
        raise Denied("count_fee_unverified")
    try:
        protected_key()
    except OSError:
        raise Denied("secret_unavailable") from None
    return table


def health(*, inspect_worker=True):
    if not all(heartbeats().values()):
        raise Denied("dispatcher_unhealthy")
    if inspect_worker:
        name = "celery@pilot-worker"
        replies = app.control.inspect(destination=[name], timeout=3).ping() or {}
        if replies.get(name) != {"ok": "pong"}:
            raise Denied("worker_unhealthy")


def review(
    *, period_start, period_end, expenses, revenue, remaining, capital_cap, allocation
):
    now = timezone.now()
    terms = mandates.smoke_terms(allocation)
    if not (
        period_start <= now.date() <= period_end
        and finance.usd(capital_cap) == 1000
        and terms.aggregate
        <= finance.usd(remaining)
        <= min(
            Decimal(1000), Decimal(1000) - finance.usd(expenses) + finance.usd(revenue)
        )
    ):
        raise Denied("original_finances_required")
    return terms


@transaction.atomic
def activate(user, **facts):
    operator(user, "finance.authorize_capital")
    configuration()
    policy.running()
    terms = review(**facts)
    obj, _ = BusinessObjective.objects.get_or_create(
        key="original-target", defaults={"target_amount": 12000, "capital_cap": 1000}
    )
    obj = BusinessObjective.objects.select_for_update().get(pk=obj.pk)
    if (
        obj.capital_cap != 1000
        or obj.target_amount != 12000
        or obj.currency != "USD"
        or BudgetAccount.objects.filter(synthetic=False).exists()
    ):
        raise Denied("pilot_already_allocated_or_objective_conflict")
    obj = finance.confirm_objective(
        user,
        obj,
        **{
            k: facts[k]
            for k in ("period_start", "period_end", "expenses", "revenue", "remaining")
        },
    )
    now = timezone.now()
    expires = min(
        now + timedelta(hours=24),
        datetime.combine(obj.period_end + timedelta(days=1), time.min, UTC)
        - timedelta(microseconds=1),
    )
    amount = terms.aggregate
    current = policy.activate(
        user,
        policy.draft(
            user,
            STANDING_SCOPE,
            False,
            1,
            {
                "allow": [],
                "deny": [policy.MAIL],
                "standing": list(mandates.OPERATIONS.values()),
                "require_approval": [],
                "max_action_usd": str(amount),
            },
        ),
    )
    account = finance.authorize(
        user,
        STANDING_SCOPE,
        False,
        dict.fromkeys(finance.EXAMPLES, amount),
        expires_at=expires,
        objective=obj,
        role_caps={STANDING.key: amount},
        tier_caps={"routine": amount},
    )
    AgentDefinition.objects.get_or_create(
        role=STANDING.key,
        prompt_version=STANDING.prompt.version,
        defaults=STANDING.db_defaults(),
    )
    return mandates.activate(
        user, account, current, terms, effective_at=now, expires_at=expires
    )


@transaction.atomic
def preflight(mandate, *, inspect_worker=True):
    table = configuration()
    health(inspect_worker=inspect_worker)
    policy.running()
    account = BudgetAccount.objects.get(pk=mandate.account_id)
    now = timezone.now()
    terms = mandates.Terms.model_validate(mandate.terms)
    current = policy.active(STANDING_SCOPE, False)
    if (
        not current
        or current.pk != mandate.policy_id
        or not all(mandates.permits(current, e) for e in mandates.OPERATIONS)
        or account.synthetic
        or not account.active
        or account.incident
        or account.expires_at <= now
        or mandates.state(mandate, now) != "active"
        or mandate.content_digest != mandates.mandate_digest(mandate)
        or terms != mandates.smoke_terms(terms.aggregate)
        or account.capital > finance.owner_balance(account.objective, now)
    ):
        raise Denied("missing_smoke_authority")
    definition = AgentDefinition.objects.filter(
        role=STANDING.key, prompt_version=STANDING.prompt.version
    ).first()
    if not definition or resolve(definition) != STANDING:
        raise Denied("workflow_denied")
    # Ensure the full first-call ceiling fits even before a count is available.
    rates = table.models["gpt-6-luna"]
    ceiling = (
        rates.input * terms.max_input + rates.output * terms.max_output
    ) / finance.MILLION
    if finance.committed(account.requests) + ceiling > min(
        account.capital,
        account.daily,
        account.monthly,
        account.routine_task,
        terms.aggregate,
    ):
        raise Denied("budget_exceeded")
    return definition


@transaction.atomic
def enqueue(user, mandate):
    mandates.owner(user, mandate.account)
    existing = MandateTask.objects.filter(mandate=mandate).first()
    if existing:
        return existing.task
    definition = preflight(mandate)
    task = mandates.assign(mandate, definition, "smoke-" + str(mandate.pk), {})
    if not AuditEvent.objects.filter(
        object_id=task.pk, operation="pilot_build"
    ).exists():
        event(task, "pilot_build", **build_identity())
    return task


def report(m):
    task_link = MandateTask.objects.filter(mandate=m).select_related("task").first()
    lines = [
        "# Controlled inference evidence",
        "",
        f"- Mandate {m.pk} ({mandates.state(m, timezone.now())})",
        f"- Allocation USD {m.terms['aggregate']}",
        f"- Expires {m.expires_at.isoformat()}",
    ]
    if not task_link:
        return "\n".join(
            lines + ["- Task unassigned", "- Observed usage and billing unknown"]
        )
    task = task_link.task
    identity = AuditEvent.objects.filter(
        object_id=task.pk, operation="pilot_build"
    ).first()
    build = identity.metadata if identity else {}
    counts = CountAttempt.objects.filter(task=task)
    requests = ProviderRequest.objects.filter(task=task).order_by("created_at")
    root = task.runs.filter(parent=None).order_by("-attempt").first()
    duration = (
        (root.finished_at - root.started_at).total_seconds()
        if root and root.started_at and root.finished_at
        else "unknown"
    )
    valid = (
        "passed" if root and root.result and task.state == "succeeded" else "unverified"
    )
    lines.extend(
        [
            f"- Build {build.get('revision', 'unknown')} / {build.get('image', 'unknown')}",
            f"- Task {task.pk} ({task.state}), correlation {task.correlation_id}",
            f"- Count dispatch markers {counts.count()}",
            f"- Inference dispatch markers {requests.filter(dispatched_at__isnull=False).count()}",
            f"- Output and evidence validation {valid}",
            f"- Duration in seconds {duration}",
        ]
    )
    for c in counts.order_by("created_at"):
        evidence = TokenCountEvidence.objects.filter(count=c).first()
        bound = evidence.input_tokens + evidence.margin if evidence else "unknown"
        lines.append(
            f"- Count {c.pk}, tariff {c.fee_version}, pricing {c.pricing_version}, certified upper bound {bound}"
        )
    exposure = Decimal(0)
    total_reserved = Decimal(0)
    for r in requests:
        total_reserved += r.reserved
        actual = (
            r.model
            if r.observed_at
            else AuditEvent.objects.filter(
                object_id=r.pk, operation="pilot_response_model"
            )
            .values_list("metadata__model", flat=True)
            .first()
        )
        if r.state in finance.HELD:
            exposure += r.reserved
        estimate = (
            r.entries.filter(kind="estimated").values_list("amount", flat=True).first()
        )
        lines.extend(
            [
                f"- Request {r.pk}, provider {r.provider}, requested {r.model}, observed model {actual or 'unknown'}",
                f"  - State {r.state}, response ID {r.provider_response_id or 'unknown'}, pricing {r.pricing_version}",
                f"  - Reserved USD {r.reserved}, estimated cost USD {estimate if estimate is not None else 'unknown'}, external bill USD {r.cost if r.state == 'billed' else 'pending / unknown'}",
            ]
        )
        for k in (
            "input_tokens",
            "output_tokens",
            "cached_input_tokens",
            "reasoning_tokens",
        ):
            v = (r.usage or {}).get(k)
            lines.append(f"  - {k} {v if v is not None else 'unknown'}")
    lines.extend(
        [
            f"- Sum of maximum reservations USD {total_reserved}",
            f"- Open financial exposure USD {exposure}",
            "- Dispatch markers record possible transmission. External billing requires independent reconciliation.",
        ]
    )
    return "\n".join(lines)
