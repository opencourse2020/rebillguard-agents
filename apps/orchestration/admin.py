from django.contrib import admin

from apps.core.models import AuditEvent

from .models import AgentRun, AgentTask, OutboxEvent


class Inspection(admin.ModelAdmin):
    actions = None

    def get_fields(self, request, obj=None):
        return self.list_display

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AgentTask)
class TaskInspection(Inspection):
    list_display = ("id", "state", "attempts", "correlation_id", "created_at")


@admin.register(AgentRun)
class RunInspection(Inspection):
    list_display = (
        "id",
        "task_id",
        "attempt",
        "outcome",
        "model",
        "error_code",
        "finished_at",
    )


@admin.register(OutboxEvent)
class OutboxInspection(Inspection):
    list_display = ("id", "topic", "state", "attempts", "error_code", "correlation_id")


@admin.register(AuditEvent)
class AuditInspection(Inspection):
    list_display = ("id", "operation", "object_id", "correlation_id", "created_at")
