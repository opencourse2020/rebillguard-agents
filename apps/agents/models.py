from django.db import models

from apps.core.models import Entity


class AgentDefinition(Entity):
    role = models.SlugField()
    definition_version = models.PositiveSmallIntegerField(default=1)
    prompt_version = models.CharField(max_length=32)
    enabled = models.BooleanField(default=True)
    model_alias = models.CharField(max_length=24, default="fake")
    tool_allowlist = models.JSONField(default=list)
    limits = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["role", "prompt_version"], name="unique_agent_version"
            )
        ]
