import uuid

from django.db import models

from apps.core.models import Entity


class SafetySwitch(Entity):
    key = models.CharField(max_length=16, unique=True, default="global")
    stopped = models.BooleanField(default=True)
    changed_by = models.CharField(max_length=64)

    class Meta:
        permissions = [
            ("operate_switch", "Operate the global kill switch"),
            ("simulate_demo", "Operate synthetic demo controls"),
        ]


class PolicyVersion(Entity):
    scope = models.SlugField()
    synthetic = models.BooleanField()
    name = models.SlugField(default="operating")
    version = models.PositiveIntegerField()
    effective_at = models.DateTimeField()
    rules = models.JSONField()
    status = models.CharField(max_length=12, default="draft")
    content_hash = models.CharField(max_length=64)
    created_by = models.CharField(max_length=64)
    activated_by = models.CharField(max_length=64, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "synthetic", "name", "version"], name="policy_revision"
            )
        ]
        permissions = [("activate_policy", "Create and activate operating policies")]

    def save(self, *args, **kwargs):
        if (
            self.pk
            and type(self).objects.filter(pk=self.pk, status="activated").exists()
        ):
            raise ValueError("immutable_policy")
        return super().save(*args, **kwargs)


class ActivePolicy(Entity):
    scope = models.SlugField()
    synthetic = models.BooleanField()
    policy = models.ForeignKey(PolicyVersion, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "synthetic"], name="one_active_policy"
            )
        ]


class ActionProposal(Entity):
    task = models.ForeignKey("orchestration.AgentTask", on_delete=models.PROTECT)
    run = models.ForeignKey(
        "orchestration.AgentRun", null=True, on_delete=models.PROTECT
    )
    correlation_id = models.UUIDField(db_index=True)
    scope = models.SlugField()
    synthetic = models.BooleanField(default=True)
    key = models.CharField(max_length=100)
    action = models.CharField(max_length=48)
    payload = models.JSONField()
    payload_digest = models.CharField(max_length=64)
    policy = models.ForeignKey(PolicyVersion, null=True, on_delete=models.PROTECT)
    proposer = models.CharField(max_length=64)
    reason = models.CharField(max_length=80)
    evidence = models.JSONField(default=list)
    expires_at = models.DateTimeField()
    state = models.CharField(max_length=16, default="pending", db_index=True)
    reviewed_by = models.CharField(max_length=64, blank=True)
    reviewed_at = models.DateTimeField(null=True)
    approved_digest = models.CharField(max_length=64, blank=True)
    approved_policy_id = models.UUIDField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["task", "key"], name="proposal_identity")
        ]
        permissions = [("review_proposal", "Approve, reject or revoke a proposal")]


class ActionExecution(Entity):
    proposal = models.OneToOneField(ActionProposal, on_delete=models.PROTECT)
    correlation_id = models.UUIDField(default=uuid.uuid4)
    executor = models.CharField(max_length=64)
    outcome = models.CharField(max_length=32)
