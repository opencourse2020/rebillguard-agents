import json
from django.core.management.base import BaseCommand, CommandError
from apps.core.models import AuditEvent
from apps.orchestration.models import AgentTask
from apps.orchestration.services import (
    enqueue,
    recover,
    PayloadConflict,
    schedule,
    audit,
)
from apps.orchestration.dispatcher import dispatch
from apps.orchestration.models import State
from django.db import transaction
from workflows.demo_prospect_review import seed


class Command(BaseCommand):
    help = "Seed, enqueue, inspect or recover the local synthetic workflow."

    def add_arguments(self, parser):
        parser.add_argument(
            "operation",
            choices=["seed", "enqueue", "status", "dispatch", "recover", "redeliver"],
        )
        parser.add_argument("--key", default="example-review")
        parser.add_argument(
            "--transient-failures", type=int, choices=range(4), default=0
        )
        parser.add_argument("--propose-email", action="store_true")

    def handle(self, operation, key, transient_failures, propose_email, **kwargs):
        if operation == "seed":
            return str(seed().id)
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
                    seed(),
                    key,
                    {
                        "transient_failures": transient_failures,
                        "propose_email": propose_email,
                    },
                )
            except PayloadConflict as exc:
                raise CommandError("idempotency_conflict") from exc
            return str(task.id)
        with transaction.atomic():
            task = AgentTask.objects.select_for_update().get(
                key=key, scope="synthetic-demo", task_type="demo_prospect_review"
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
                    "outbox": list(
                        task.events.order_by("created_at").values_list(
                            "state", flat=True
                        )
                    ),
                }
            )
