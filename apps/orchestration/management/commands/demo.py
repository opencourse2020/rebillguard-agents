import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.agents.accounting import Usage
from apps.agents.limits import Fault
from apps.agents.roles import EXECUTIVE, PROSPECT, SCOPE
from apps.core.models import AuditEvent
from apps.orchestration.dispatcher import dispatch
from apps.orchestration.models import AgentTask, State
from apps.orchestration.services import (
    PayloadConflict,
    audit,
    enqueue,
    recover,
    schedule,
)
from workflows.demo_executive import seed_executive
from workflows.demo_prospect_review import seed


class Command(BaseCommand):
    help = "Seed, enqueue, inspect or recover the local synthetic workflow."

    def add_arguments(self, parser):
        parser.add_argument(
            "operation",
            choices=["seed", "enqueue", "status", "dispatch", "recover", "redeliver"],
        )
        parser.add_argument(
            "--role", choices=["prospect", "executive"], default="prospect"
        )
        parser.add_argument(
            "--complexity",
            choices=["routine", "standard", "complex"],
            default="standard",
        )
        parser.add_argument("--key", default="example-review")
        parser.add_argument(
            "--transient-failures", type=int, choices=range(4), default=0
        )
        parser.add_argument("--propose-email", action="store_true")

    def handle(
        self,
        operation,
        key,
        transient_failures,
        propose_email,
        role,
        complexity,
        **kwargs,
    ):
        executive = role == "executive"
        seed_role = seed_executive if executive else seed
        if operation == "seed":
            return str(seed_role().id)
        if operation == "dispatch":
            count, ok = dispatch()
            if not ok:
                raise CommandError("broker_unavailable")
            return f"published={count}"
        if operation == "recover":
            return f"expired={recover()}"
        if operation == "enqueue":
            try:
                task = enqueue(
                    seed_role(),
                    key,
                    {
                        "transient_failures": transient_failures,
                        "propose_email": propose_email,
                        **({"complexity": complexity} if executive else {}),
                    },
                )
            except PayloadConflict as exc:
                raise CommandError("idempotency_conflict") from exc
            except Fault as exc:
                raise CommandError(exc.code) from None
            return str(task.id)
        with transaction.atomic():
            task = AgentTask.objects.select_for_update().get(
                key=key, scope=SCOPE, task_type=EXECUTIVE if executive else PROSPECT
            )
            if operation == "redeliver":
                if task.state in (State.QUEUED, State.RETRY):
                    schedule(task)
                    audit(task, "redelivery_requested")
                return str(task.id)
            return json.dumps(
                {
                    "id": str(task.id),
                    "state": task.state,
                    "attempts": task.attempts,
                    "runs": list(
                        task.runs.order_by("attempt").values(
                            "attempt", "outcome", "error_code"
                        )
                    ),
                    "audit": list(
                        AuditEvent.objects.filter(object_id=task.id)
                        .order_by("created_at")
                        .values_list("operation", flat=True)
                    ),
                    **(runtime_status(task) if executive else {}),
                    "outbox": list(
                        task.events.order_by("created_at").values_list(
                            "state", flat=True
                        )
                    ),
                }
            )


def runtime_status(task):
    rows = list(
        task.runs.filter(attempt=task.attempts)
        .order_by("started_at")
        .values(
            "id",
            "parent_id",
            "role",
            "definition_version",
            "prompt_version",
            "prompt_hash",
            "execution_status",
            "routing",
            "provider",
            "model",
            "usage",
            "cost_state",
            "estimated_cost_usd",
            "result",
        )
    )
    total = Usage.zero()
    for row in rows:
        total = total.plus(Usage.model_validate(row["usage"]))
        row["id"] = str(row["id"])
        row["parent_id"] = str(row["parent_id"]) if row["parent_id"] else None
        if row["estimated_cost_usd"] is not None:
            row["estimated_cost_usd"] = str(row["estimated_cost_usd"])
    return {
        "correlation_id": str(task.correlation_id),
        "executions": rows,
        "attempt_usage": total.model_dump(),
        "actual_api_spend_usd": "0.00",
    }
