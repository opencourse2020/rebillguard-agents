import hashlib
import json
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.agents.registry import SyntheticInput
from apps.core.models import AuditEvent
from workflows.demo_prospect_review import ROLE

from .models import AgentRun, AgentTask, OutboxEvent, State

MAX_ATTEMPTS = 3
LEASE = timedelta(seconds=60)


class PayloadConflict(ValueError):
    pass


def audit(task, operation, **metadata):
    AuditEvent.objects.create(
        object_id=task.id,
        correlation_id=task.correlation_id,
        operation=operation,
        metadata=metadata,
    )


def schedule(task):
    OutboxEvent.objects.create(
        task=task,
        correlation_id=task.correlation_id,
        payload={"task_id": str(task.id)},
        due=task.due,
    )


@transaction.atomic
def enqueue(agent, key, payload):
    data = SyntheticInput.model_validate(payload).model_dump(mode="json")
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    task, created = AgentTask.objects.get_or_create(
        scope="synthetic-demo",
        task_type=ROLE,
        key=key,
        defaults={"digest": digest, "agent": agent, "payload": data},
    )
    if task.digest != digest:
        raise PayloadConflict("idempotency_conflict")
    if created:
        schedule(task)
        audit(task, "enqueued")
    return task


@transaction.atomic
def claim(task_id):
    task = (
        AgentTask.objects.select_for_update(of=("self",))
        .select_related("agent")
        .get(pk=task_id)
    )
    now = timezone.now()
    if task.state not in (State.QUEUED, State.RETRY) or task.due > now:
        return None
    if (task.deadline and task.deadline <= now) or not (
        task.agent.enabled
        and task.agent.role == ROLE
        and task.agent.prompt_version == "p1-v1"
        and task.agent.model_alias == "fake"
    ):
        task.state = State.BLOCKED
        task.save(update_fields=["state"])
        audit(task, "blocked")
        return None
    task.state = State.RUNNING
    task.attempts += 1
    task.lease_token = uuid.uuid4()
    task.lease_until = now + LEASE
    task.save()
    AgentRun.objects.create(
        task=task,
        attempt=task.attempts,
        provider="fake",
        model=settings.MODEL_ALIASES["fake"],
        prompt_version=task.agent.prompt_version,
        outcome="running",
        usage={"input_tokens": 0, "output_tokens": 0},
    )
    audit(task, "claimed", attempt=task.attempts)
    return task


def close_attempt(task, outcome, code="", result=None):
    now = timezone.now()
    task.runs.filter(attempt=task.attempts).update(
        outcome=outcome, error_code=code, result=result, finished_at=now
    )
    if code in ("lease_expired", "transient") and task.attempts < MAX_ATTEMPTS:
        task.state = State.RETRY
        task.due = now + timedelta(seconds=2 ** (task.attempts - 1))
        schedule(task)
    else:
        task.state = State.SUCCEEDED if outcome == "succeeded" else State.FAILED
    task.lease_token = task.lease_until = None
    task.save()
    audit(task, task.state, attempt=task.attempts, code=code)


@transaction.atomic
def finish(task_id, token, *, output=None, error=""):
    from apps.governance.policy import decision

    task = AgentTask.objects.select_for_update().get(pk=task_id)
    if (
        task.state != State.RUNNING
        or task.lease_token != token
        or task.lease_until <= timezone.now()
    ):
        return False
    if error:
        close_attempt(
            task,
            "failed",
            error if error in ("transient", "invalid_output") else "handler_failure",
        )
    else:
        from apps.agents.registry import Envelope

        envelope = Envelope.model_validate(output)
        if envelope.task_id != task.id:
            close_attempt(task, "failed", "invalid_output")
            return False
        for proposal in envelope.proposed_actions:
            audit(
                task,
                "action_" + decision(proposal.action_type),
                action=proposal.action_type.value,
            )
        close_attempt(
            task,
            "succeeded" if envelope.status in ("ok", "needs_evidence") else "failed",
            result=envelope.model_dump(mode="json"),
        )
    return True


def recover():
    count = 0
    while True:
        with transaction.atomic():
            task = (
                AgentTask.objects.select_for_update(skip_locked=True)
                .filter(state=State.RUNNING, lease_until__lte=timezone.now())
                .order_by("lease_until")
                .first()
            )
            if task is None:
                return count
            close_attempt(task, "expired", "lease_expired")
            count += 1
