"""Bounded PostgreSQL recovery cycles. Publishing runs outside these transactions."""

from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.finance import services as finance
from apps.finance.models import ProviderRequest
from apps.governance.models import ActionProposal, SafetySwitch

from .models import AgentTask, OutboxEvent, ServicePulse, State
from .services import audit, close_attempt, schedule

ACTIVE = (State.RUNNING, State.RETRY, State.QUEUED)
BATCH = 50


def eligible(now):
    cutoff = now - timedelta(seconds=settings.RAOS_RECOVERY_GRACE)
    pending = OutboxEvent.objects.filter(
        task_id=OuterRef("pk"), state__in=["pending", "sending"]
    )
    sent = (
        OutboxEvent.objects.filter(task_id=OuterRef("pk"), state="sent")
        .annotate(at=Coalesce("sent_at", "created_at"))
        .order_by("-at")
    )
    return (
        AgentTask.objects.filter(state__in=ACTIVE)
        .annotate(awaiting=Exists(pending), last_sent=Subquery(sent.values("at")[:1]))
        .filter(
            Q(deadline__lte=now)
            | Q(state=State.RUNNING, lease_until__lte=now)
            | (
                Q(
                    state__in=[State.QUEUED, State.RETRY],
                    due__lte=cutoff,
                    awaiting=False,
                )
                & (Q(last_sent=None) | Q(last_sent__lte=cutoff))
            )
        )
    )


@transaction.atomic
def repair_task(pk):
    now = timezone.now()
    task = (
        eligible(now)
        .select_for_update(skip_locked=True, of=("self",))
        .filter(pk=pk)
        .first()
    )
    if not task:
        return False
    if task.deadline and task.deadline <= now:
        if task.state == State.RUNNING:
            close_attempt(task, "failed", "timeout")
        else:
            task.state = State.FAILED
            task.save(update_fields=["state"])
            audit(task, "deadline_exceeded")
    elif task.state == State.RUNNING:
        close_attempt(task, "expired", "lease_expired")
    elif task.recovery_generation >= settings.RAOS_RECOVERY_GENERATIONS:
        task.state = State.FAILED
        task.save(update_fields=["state"])
        audit(task, "notification_exhausted", generation=task.recovery_generation)
    else:
        task.recovery_generation += 1
        task.due = now + timedelta(seconds=min(60, 2**task.recovery_generation))
        task.save(update_fields=["recovery_generation", "due"])
        schedule(task)
        audit(task, "notification_recovered", generation=task.recovery_generation)
    if task.state == State.FAILED:
        from apps.finance.mandates import close_smoke

        close_smoke(task)
    return True


def stale(now):
    cutoff = now - timedelta(seconds=settings.RAOS_FINANCIAL_GRACE)
    return ProviderRequest.objects.filter(
        Q(state="reserved", created_at__lte=cutoff)
        | Q(state="dispatched", dispatched_at__lte=cutoff)
        | Q(state="received", received_at__lte=cutoff)
        | Q(state="observed")
    )


@transaction.atomic
def repair_charge(pk):
    # Re-read eligibility after locking so a fresh dispatch cannot be swept as an old reservation.
    _, r = finance.lock_account_request(pk)
    if stale(timezone.now()).filter(pk=pk).exists():
        if r.state == "observed":
            finance.settle(pk)
        else:
            finance.interrupted(pk)
        return True
    return False


def reconcile():
    tasks = list(
        eligible(timezone.now()).order_by("due").values_list("pk", flat=True)[:BATCH]
    )
    charges = list(
        stale(timezone.now())
        .order_by("created_at")
        .values_list("pk", flat=True)[:BATCH]
    )
    return sum(repair_task(pk) for pk in tasks), sum(
        repair_charge(pk) for pk in charges
    )


def pulse(component):
    ServicePulse.objects.update_or_create(
        component=component, defaults={"last_success": timezone.now()}
    )


def heartbeats():
    healthy = set(
        ServicePulse.objects.filter(
            last_success__gte=timezone.now() - timedelta(seconds=30)
        ).values_list("component", flat=True)
    )
    return {k: k in healthy for k in ("dispatcher", "reconciler")}


def inspect():
    now = timezone.now()
    return {
        **heartbeats(),
        "overdue_tasks": eligible(now).count(),
        "repeated_failures": AgentTask.objects.filter(
            attempts__gte=2, state__in=[State.RETRY, State.FAILED]
        ).count(),
        "pending_approvals": ActionProposal.objects.filter(
            state="pending", expires_at__gt=now
        ).count(),
        "uncertain_charges": ProviderRequest.objects.filter(state="uncertain").count(),
        "stale_charges": stale(now).count(),
        "abandoned_publishers": OutboxEvent.objects.filter(
            state="sending", lease_until__lte=now
        ).count(),
        "kill_switch": not SafetySwitch.objects.filter(
            key="global", stopped=False
        ).exists(),
    }
