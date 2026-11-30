import time
from datetime import timedelta

from asgiref.sync import async_to_sync
from billiard.exceptions import SoftTimeLimitExceeded
from django.utils import timezone

from apps.agents.limits import Fault
from apps.agents.models import AgentDefinition
from apps.agents.roles import (
    COMMERCIAL_SCOPES,
    CURRENT,
    GOVERNED,
    MAIL_ROLES,
    STANDING,
    resolve,
)
from apps.agents.runtime import Runtime
from config.celery import app

from .services import LEASE, claim, finish


@app.task(
    name="raos.synthetic_review", ignore_result=True, soft_time_limit=50, time_limit=55
)
def execute(task_id):
    task = claim(task_id)
    if task is None:
        return
    try:
        role = resolve(task.agent)
        # Load the known graph before entering the purely local async execution.
        definitions = {role.key: role}
        for row in AgentDefinition.objects.filter(role__in=role.delegates):
            if row.prompt_version == CURRENT[row.role].prompt.version:
                definitions[row.role] = resolve(row)
        end = task.lease_until - LEASE + timedelta(seconds=role.limits.seconds)
        if task.deadline:
            end = min(end, task.deadline)
        root_id = task.runs.get(attempt=task.attempts, parent__isnull=True).id
        provider = None
        if role.key in MAIL_ROLES:
            from apps.communications.workflow import provider_for

            provider = provider_for(task, root_id)
        elif role.key in COMMERCIAL_SCOPES:
            from apps.crm.workflow import provider_for

            provider = provider_for(task, root_id)
        elif role in (GOVERNED, STANDING):
            from django.conf import settings

            from apps.agents.governed_provider import GovernedProvider
            from apps.finance.services import Binding
            from workflows.p3_provider_fixture import respond

            # A synthetic grant can never select a real adapter. Live requires an independent real approval.
            real = (
                settings.RAOS_LIVE
                and task.actionproposal_set.filter(
                    synthetic=False, action="provider.responses", state="approved"
                ).exists()
            )
            if role == STANDING:
                from apps.finance.models import MandateTask

                assignment = (
                    MandateTask.objects.select_related("mandate__account")
                    .filter(task=task)
                    .first()
                )
                if assignment is None:
                    raise Fault("policy_blocked")
                real = not assignment.mandate.account.synthetic
                if real and settings.RAOS_PILOT:
                    from apps.core.controls import Denied
                    from apps.finance.pilot import check_task_build, preflight

                    try:
                        check_task_build(task)
                        preflight(assignment.mandate, inspect_worker=False)
                    except Denied:
                        raise Fault("policy_blocked") from None
            provider = GovernedProvider(
                Binding(
                    task.id,
                    task.attempts,
                    root_id,
                    task.lease_token,
                    synthetic=not real,
                    standing=role == STANDING,
                ),
                fixture=None if real else respond,
            )
        # Return thread-sensitive ORM work to this synchronous worker connection.
        records = async_to_sync(Runtime(definitions, provider).execute)(
            role,
            task.payload,
            task_id=task.id,
            attempt=task.attempts,
            correlation_id=task.correlation_id,
            scope=task.scope,
            deadline=time.monotonic() + (end - timezone.now()).total_seconds(),
            root_id=root_id,
        )
        finish(task.id, task.lease_token, records=records)
    except SoftTimeLimitExceeded:
        finish(task.id, task.lease_token, error="timeout")
    except Fault as exc:
        finish(task.id, task.lease_token, error=exc.code)
    except Exception:
        finish(task.id, task.lease_token, error="handler_failure")
