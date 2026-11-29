import uuid

from django.db import models
from django.utils import timezone

from apps.core.models import Entity


class State(models.TextChoices):
    QUEUED = "queued"
    RUNNING = "running"
    RETRY = "retry_wait"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"
    CANCELLED = "cancelled"


class AgentTask(Entity):
    task_type = models.CharField(max_length=48)
    scope = models.CharField(max_length=64)
    key = models.CharField(max_length=80)
    digest = models.CharField(max_length=64)
    payload = models.JSONField()
    agent = models.ForeignKey("agents.AgentDefinition", on_delete=models.PROTECT)
    state = models.CharField(
        max_length=16, choices=State, default=State.QUEUED, db_index=True
    )
    priority = models.SmallIntegerField(default=0)
    attempts = models.PositiveIntegerField(default=0)
    deadline = models.DateTimeField(null=True)
    due = models.DateTimeField(default=timezone.now)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True, db_index=True)
    recovery_generation = models.PositiveSmallIntegerField(default=0)
    correlation_id = models.UUIDField(default=uuid.uuid4, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task_type", "scope", "key"], name="scoped_logical_task"
            )
        ]


class AgentRun(Entity):
    task = models.ForeignKey(AgentTask, on_delete=models.PROTECT, related_name="runs")
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, related_name="children"
    )
    role = models.CharField(max_length=48, blank=True)
    definition_version = models.PositiveSmallIntegerField(null=True)
    prompt_id = models.CharField(max_length=48, blank=True)
    prompt_hash = models.CharField(max_length=64, blank=True)
    routing = models.JSONField(default=dict)
    execution_status = models.CharField(max_length=32, blank=True)
    estimated_cost_usd = models.DecimalField(
        max_digits=20, decimal_places=10, null=True
    )
    pricing_version = models.CharField(max_length=64, blank=True)
    started_at = models.DateTimeField(null=True)
    attempt = models.PositiveIntegerField()
    provider = models.CharField(max_length=24)
    model = models.CharField(max_length=80)
    prompt_version = models.CharField(max_length=32)
    finished_at = models.DateTimeField(null=True)
    outcome = models.CharField(
        max_length=16,
        choices=[
            (x, x) for x in ("running", "succeeded", "failed", "expired", "blocked")
        ],
    )
    error_code = models.CharField(max_length=32, blank=True)
    usage = models.JSONField(default=dict)
    cost_state = models.CharField(max_length=16, default="free")
    result = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task", "attempt"],
                condition=models.Q(parent__isnull=True),
                name="unique_root_attempt",
            ),
            models.UniqueConstraint(
                fields=["parent", "role"],
                condition=models.Q(parent__isnull=False),
                name="unique_delegated_role",
            ),
        ]


class OutboxEvent(Entity):
    task = models.ForeignKey(AgentTask, on_delete=models.PROTECT, related_name="events")
    generation = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True)
    topic = models.CharField(max_length=48, default="task.execute")
    schema_version = models.PositiveSmallIntegerField(default=1)
    payload = models.JSONField()
    correlation_id = models.UUIDField(db_index=True)
    due = models.DateTimeField(db_index=True)
    lease_token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    attempts = models.PositiveIntegerField(default=0)
    state = models.CharField(
        max_length=12,
        choices=[(x, x) for x in ("pending", "sending", "sent")],
        default="pending",
        db_index=True,
    )
    error_code = models.CharField(max_length=32, blank=True)


class ServicePulse(models.Model):
    component = models.CharField(primary_key=True, max_length=16)
    last_success = models.DateTimeField(null=True)
