from django.db import models
from django.utils import timezone

from apps.core.models import Entity


class KnowledgeSource(Entity):
    scope = models.SlugField(db_index=True)
    label = models.SlugField()
    content = models.JSONField()
    content_hash = models.CharField(max_length=64)
    registered_by = models.CharField(max_length=64)
    expires_at = models.DateTimeField(null=True)
    invalidated_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "label", "content_hash"], name="source_revision"
            )
        ]
        permissions = [("verify_memory", "Verify and invalidate scoped memory")]


class MemorySeries(Entity):
    scope = models.SlugField(db_index=True)
    key = models.SlugField(max_length=80)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["scope", "key"], name="scope_memory_key")
        ]


class MemoryRecord(Entity):
    series = models.ForeignKey(
        MemorySeries, on_delete=models.PROTECT, related_name="revisions"
    )
    revision = models.PositiveIntegerField()
    category = models.CharField(max_length=20)
    kind = models.CharField(max_length=20)
    content = models.JSONField()
    content_hash = models.CharField(max_length=64)
    verified = models.BooleanField(default=False)
    actor = models.CharField(max_length=64)
    sensitivity = models.CharField(max_length=16, default="synthetic")
    valid_from = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True)
    retired_at = models.DateTimeField(null=True)
    modified_at = models.DateTimeField(auto_now=True)
    supersedes = models.ForeignKey("self", null=True, on_delete=models.PROTECT)
    task = models.ForeignKey(
        "orchestration.AgentTask", null=True, on_delete=models.PROTECT
    )
    invocation_id = models.UUIDField(null=True)
    sources = models.ManyToManyField(KnowledgeSource, through="MemoryEvidence")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["series", "revision"], name="memory_revision"
            )
        ]
        indexes = [models.Index(fields=["series", "verified", "retired_at"])]


class MemoryEvidence(Entity):
    record = models.ForeignKey(MemoryRecord, on_delete=models.PROTECT)
    source = models.ForeignKey(KnowledgeSource, on_delete=models.PROTECT)
    source_hash = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["record", "source"], name="memory_evidence_once"
            )
        ]
