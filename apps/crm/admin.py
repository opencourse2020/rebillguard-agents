from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied

from apps.core.controls import Denied

from . import qualification, services
from .models import (
    Assessment,
    BusinessContact,
    CandidateRecord,
    Evidence,
    HistoricalContact,
    Prospect,
    ResearchBatch,
    ResearchTask,
    Source,
    StatusEvent,
    Suppression,
    Verification,
)


class Inspection(admin.ModelAdmin):
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    list_per_page = 50


@admin.register(Prospect)
class ProspectAdmin(Inspection):
    list_display = (
        "legal_name",
        "domain",
        "scope",
        "status",
        "score",
        "priority",
        "current_ready",
        "last_verified_at",
    )
    search_fields = ("legal_name", "trading_name", "domain", "identifiers__value")
    list_filter = ("scope", "status", "priority", "identity_conflict")
    actions = ("reassess", "suppress_prospect")

    @admin.display(boolean=True, description="Current outreach eligibility")
    def current_ready(self, obj):
        return qualification.ready(obj)

    def has_reassess_permission(self, request):
        return request.user.has_perm("crm.operate_research")

    @admin.action(
        permissions=["reassess"], description="Recalculate deterministic qualification"
    )
    def reassess(self, request, queryset):
        for item in queryset[:50]:
            qualification.operator_assess(request.user, item.scope, item.pk)

    def has_suppress_permission(self, request):
        return request.user.has_perm("crm.manage_suppression")

    @admin.action(permissions=["suppress"], description="Suppress selected companies")
    def suppress_prospect(self, request, queryset):
        for item in queryset[:50]:
            services.suppress(request.user, item.scope, "prospect", str(item.pk))


@admin.register(CandidateRecord)
class CandidateAdmin(Inspection):
    list_display = ("key", "source", "outcome", "prospect", "resolved_at")
    list_filter = ("outcome", "source__scope")
    search_fields = ("key", "prospect__legal_name")
    actions = ("dismiss_conflicts",)

    def has_verify_permission(self, request):
        return request.user.has_perm("crm.verify_prospect")

    @admin.action(
        permissions=["verify"],
        description="Confirm selected conflicts are distinct businesses",
    )
    def dismiss_conflicts(self, request, queryset):
        for record in queryset.filter(outcome="conflict")[:50]:
            services.dismiss_duplicate(request.user, record.source.scope, record.pk)


@admin.register(Assessment)
class AssessmentAdmin(Inspection):
    list_display = ("prospect", "score", "priority", "policy_version", "created_at")
    list_filter = ("policy_version", "priority")
    actions = ("review",)

    def has_verify_permission(self, request):
        return request.user.has_perm("crm.verify_prospect")

    @admin.action(
        permissions=["verify"], description="Independently verify operator assessments"
    )
    def review(self, request, queryset):
        reviewed = 0
        for record in queryset.select_related("prospect")[:50]:
            try:
                qualification.operator_review(
                    request.user, record.prospect.scope, record.pk
                )
            except (Denied, PermissionDenied):
                continue
            reviewed += 1
        self.message_user(request, f"Reviewed {reviewed} assessments.", messages.INFO)


@admin.register(ResearchBatch)
class BatchAdmin(Inspection):
    list_display = ("key", "scope", "market", "created_at", "progress")
    search_fields = ("key", "market")

    @admin.display(description="Finished jobs")
    def progress(self, obj):
        return f"{obj.jobs.filter(task__state__in=['succeeded', 'failed', 'blocked']).count()}/{obj.jobs.count()}"


@admin.register(Evidence)
class EvidenceAdmin(Inspection):
    list_display = ("prospect", "claim", "state", "source", "observed_at", "expires_at")
    list_filter = ("claim", "state", "source__scope")
    search_fields = ("prospect__legal_name", "source__reference")


@admin.register(BusinessContact)
class ContactAdmin(Inspection):
    list_display = ("address", "prospect", "channel", "delivery", "published_source")
    search_fields = ("address", "prospect__legal_name")
    list_select_related = ("proof__source", "prospect")

    @admin.display(description="Published source")
    def published_source(self, obj):
        return obj.proof.source.reference


for model in (
    HistoricalContact,
    ResearchTask,
    Source,
    StatusEvent,
    Suppression,
    Verification,
):
    admin.site.register(model, Inspection)
