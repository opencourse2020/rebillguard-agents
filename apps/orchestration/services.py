import hashlib
import json
import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from django.db import transaction
from django.utils import timezone
from pydantic import ValidationError

from apps.agents.accounting import estimate
from apps.agents.limits import CODES, Fault, bounded_json
from apps.agents.roles import (
    COMMERCIAL_SCOPES,
    MAIL_ROLES,
    REGISTERED,
    evidence_for,
    resolve,
    scope_for,
    supported_references,
)
from apps.core.controls import Denied
from apps.core.models import AuditEvent
from apps.governance.policy import decision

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
        generation=task.recovery_generation,
        payload={"task_id": str(task.id)},
        due=task.due,
    )


@transaction.atomic
def enqueue(agent, key, payload):
    role = resolve(agent)
    bounded_json(payload, role.limits.input_bytes, "input_limit")
    data = role.input_schema.model_validate(payload).model_dump(mode="json")
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    task, created = AgentTask.objects.get_or_create(
        scope=scope_for(role),
        task_type=role.key,
        key=key,
        defaults={"digest": digest, "agent": agent, "payload": data},
    )
    if task.digest != digest or task.agent_id != agent.id:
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
    try:
        role = resolve(task.agent)
        if (
            task.task_type != role.key
            or task.scope != scope_for(role)
            or task.attempts >= role.limits.max_attempts
        ):
            raise Fault("definition_denied")
        if task.deadline and task.deadline <= now:
            raise Fault("timeout")
    except Fault as exc:
        task.state = State.BLOCKED
        task.save(update_fields=["state"])
        from apps.finance.mandates import close_smoke

        close_smoke(task)
        audit(task, "blocked", code=exc.code)
        return None
    task.state = State.RUNNING
    task.attempts += 1
    task.lease_token = uuid.uuid4()
    task.lease_until = now + LEASE
    task.save()
    AgentRun.objects.create(
        task=task,
        attempt=task.attempts,
        role=role.key,
        definition_version=role.version,
        provider="fake",
        model="fake-local",
        prompt_version=role.prompt.version,
        prompt_hash=role.prompt.digest,
        prompt_id=role.prompt.id,
        started_at=now,
        outcome="running",
    )
    audit(task, "claimed", attempt=task.attempts)
    return task


def close_attempt(task, outcome, code="", result=None, status=None):
    now = timezone.now()
    root = task.runs.get(attempt=task.attempts, parent__isnull=True)
    root.outcome, root.error_code, root.result, root.finished_at = (
        outcome,
        code,
        result,
        now,
    )
    root.execution_status = status or code or outcome
    root.save(
        update_fields=[
            "outcome",
            "error_code",
            "result",
            "finished_at",
            "execution_status",
        ]
    )
    role = REGISTERED.get((task.task_type, root.prompt_version))
    attempts = role.limits.max_attempts if role else MAX_ATTEMPTS
    from apps.finance.mandates import close_smoke

    single_smoke = close_smoke(task)
    if (
        not single_smoke
        and code in ("lease_expired", "transient")
        and task.attempts < attempts
    ):
        task.state = State.RETRY
        task.due = now + timedelta(seconds=2 ** (task.attempts - 1))
        schedule(task)
    else:
        task.state = {"succeeded": State.SUCCEEDED, "blocked": State.BLOCKED}.get(
            outcome, State.FAILED
        )
    task.lease_token = task.lease_until = None
    task.save()
    audit(task, task.state, attempt=task.attempts, code=code)


def record_proposals(task, envelope, run=None):
    from apps.governance.services import propose

    for proposal in envelope.proposed_actions:
        if run is None:
            run = task.runs.get(attempt=task.attempts, parent=None)
        propose(
            task,
            proposal.action_type.value,
            {"target": proposal.target},
            key=f"{run.pk}-{proposal.action_type.value}",
            proposer="agent:" + run.role,
            reason="runtime_proposal",
            run=run,
            evidence=envelope.evidence_refs,
        )
        audit(
            task,
            "action_" + decision(proposal.action_type),
            action=proposal.action_type.value,
        )


def persist_records(task, records):
    root = task.runs.get(attempt=task.attempts, parent__isnull=True)
    if records[0].id != root.id or records[0].parent is not None:
        raise Fault("invalid_output")
    for record in records:
        when = datetime.fromtimestamp(record.finished_at, UTC)
        cost_state, cost, price_version = estimate(
            record.provider, record.model, record.usage, on_date=when.date()
        )
        row = (
            root
            if record.parent is None
            else AgentRun(
                pk=record.id, parent_id=record.parent, task=task, attempt=task.attempts
            )
        )
        row.role, row.definition_version = record.role.key, record.role.version
        row.prompt_id, row.prompt_version, row.prompt_hash = (
            record.role.prompt.id,
            record.role.prompt.version,
            record.role.prompt.digest,
        )
        row.routing = asdict(record.route) if record.route else {}
        row.provider, row.model = record.provider, record.model or ""
        row.usage = record.usage.model_dump()
        row.cost_state, row.estimated_cost_usd, row.pricing_version = (
            cost_state,
            cost,
            price_version,
        )
        row.started_at = datetime.fromtimestamp(record.started_at, UTC)
        row.finished_at = when
        row.execution_status = record.status
        row.error_code = (
            record.error_code
            if record.error_code in CODES
            else ("handler_failure" if record.error_code else "")
        )
        row.outcome = "failed" if row.error_code else "succeeded"
        if record.output:
            row.result = record.output.model_dump(mode="json")
        row.save()
        if record.output:
            record_proposals(task, record.output, row)
        if not records[0].error_code:
            from apps.memory.services import write

            for proposal in record.memory_proposals:
                write(task.scope, proposal, task=task, invocation=record.id)
        if record.parent:
            audit(
                task,
                "delegated_run",
                parent=str(record.parent),
                run=str(record.id),
                role=row.role,
                status=row.execution_status,
            )
    return records[0]


@transaction.atomic
def finish(task_id, token, *, output=None, error="", records=None):
    task = AgentTask.objects.select_for_update().get(pk=task_id)
    now = timezone.now()
    if (
        task.state != State.RUNNING
        or task.lease_token != token
        or task.lease_until <= now
    ):
        return False
    if task.deadline and task.deadline <= now:
        close_attempt(task, "failed", "timeout")
        return False
    if records:
        root = persist_records(task, records)
        output, error = root.output, root.error_code
    if error:
        close_attempt(
            task,
            "blocked" if error == "policy_blocked" else "failed",
            error if error in CODES else "handler_failure",
        )
    else:
        # Also validate direct P1 service callers at the durable write boundary.
        try:
            role = REGISTERED[(task.task_type, task.agent.prompt_version)]
            envelope = role.output_schema.model_validate(output)
            data = role.input_schema.model_validate(task.payload)
            if envelope.task_id != task.id or not supported_references(
                envelope, evidence_for(data)
            ):
                raise Fault("invalid_output")
        except (KeyError, ValidationError, Fault):
            close_attempt(task, "failed", "invalid_output")
            return False
        if role.key in COMMERCIAL_SCOPES and envelope.status in {
            "ok",
            "needs_evidence",
        }:
            from apps.crm.workflow import commit_result

            try:
                with transaction.atomic():
                    commit_result(task, role, envelope)
            except Denied:
                close_attempt(task, "blocked", "policy_blocked")
                return False
        if role.key in MAIL_ROLES and envelope.status == "ok":
            from apps.communications.workflow import (
                commit_result as commit_communication,
            )

            try:
                with transaction.atomic():
                    commit_communication(task, role, envelope)
            except Denied:
                from apps.communications.models import FollowUpTask

                FollowUpTask.objects.filter(
                    job=task, state__in=["scheduled", "prepared"]
                ).update(state="paused")
                close_attempt(task, "blocked", "policy_blocked")
                return False
        if not records:
            record_proposals(task, envelope)
        outcome = {
            "ok": "succeeded",
            "needs_evidence": "succeeded",
            "blocked": "blocked",
            "failed": "failed",
        }[envelope.status]
        close_attempt(
            task,
            outcome,
            result=envelope.model_dump(mode="json"),
            status=envelope.status,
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
