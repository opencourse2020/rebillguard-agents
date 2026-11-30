from django.contrib import admin, messages

from apps.core.controls import Denied
from apps.orchestration.admin import Inspection

from .models import ActionProposal, PolicyVersion, SafetySwitch
from .services import review, switch


@admin.register(ActionProposal)
class Proposals(Inspection):
    list_display = (
        "id",
        "scope",
        "synthetic",
        "action",
        "payload_digest",
        "state",
        "expires_at",
    )
    actions = ["approve", "reject", "revoke"]

    def has_review_permission(self, request):
        return request.user.has_perm("governance.review_proposal")

    def decide(self, request, rows, verb):
        for row in rows:
            try:
                review(request.user, row, verb)
            except Denied as exc:
                self.message_user(request, f"{row.pk} {exc}", level=messages.WARNING)

    @admin.action(permissions=["review"], description="Approve selected proposals")
    def approve(self, request, rows):
        self.decide(request, rows, "approve")

    @admin.action(permissions=["review"], description="Reject selected proposals")
    def reject(self, request, rows):
        self.decide(request, rows, "reject")

    @admin.action(permissions=["review"], description="Revoke selected approvals")
    def revoke(self, request, rows):
        self.decide(request, rows, "revoke")

    def get_fields(self, request, obj=None):
        return (
            *self.list_display,
            "payload",
            "policy",
            "reason",
            "evidence",
            "proposer",
            "reviewed_by",
            "task",
            "run",
        )


@admin.register(PolicyVersion)
class Policies(Inspection):
    list_display = ("id", "scope", "synthetic", "version", "status", "content_hash")


@admin.register(SafetySwitch)
class Switch(Inspection):
    list_display = ("key", "stopped", "changed_by")
    actions = ["emergency_stop", "resume"]

    def has_operate_permission(self, request):
        return request.user.has_perm("governance.operate_switch")

    @admin.action(
        permissions=["operate"],
        description="Stop governed external actions immediately",
    )
    def emergency_stop(self, request, queryset):
        if queryset.filter(key="global").exists():
            switch(request.user, True)

    @admin.action(
        permissions=["operate"],
        description="Resume evaluation of individually authorized actions",
    )
    def resume(self, request, queryset):
        if queryset.filter(key="global").exists():
            switch(request.user, False)
