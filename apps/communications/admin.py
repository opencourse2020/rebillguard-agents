from django.contrib import admin, messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils.html import format_html
from django.views.decorators.http import require_GET, require_POST

from apps.core.controls import Denied
from apps.crm.admin import Inspection

from . import models as m
from . import outbound, policy
from .metrics import metrics
from .sync import reconcile_history, synchronize


class Private(Inspection):
    box_path = "mailbox"
    contact_path = ""

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("communications.inspect_mailbox")

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def get_queryset(self, request):
        from django.db.models import F

        data = super().get_queryset(request)
        prefix = self.box_path + "__" if self.box_path else ""
        data = data.filter(**{prefix + "read_authorized": True})
        if self.contact_path:
            data = data.filter(**{prefix + "participants": F(self.contact_path)})
        return data.distinct()

    def operate(self, request, queryset, operation):
        for item in queryset[:25]:
            try:
                operation(request.user, item)
            except Denied as exc:
                self.message_user(request, str(exc), messages.ERROR)


@admin.register(m.MailboxConnection)
class MailboxAdmin(Private):
    box_path = ""
    list_display = (
        "address",
        "mode",
        "scope",
        "read_authorized",
        "send_authorized",
        "identity_verified_at",
    )
    actions = ["sync"]
    readonly_fields = ("reports",)

    @admin.display(description="Operator reports")
    def reports(self, obj):
        base = (
            reverse("admin:communications_mailboxconnection_changelist")
            + str(obj.pk)
            + "/"
        )
        return format_html(
            '<a href="{}metrics/">Commercial metrics</a> · <a href="{}history-preview/">Preview CRM history</a>',
            base,
            base,
        )

    def has_sync_permission(self, request):
        return request.user.has_perm("communications.operate_mailbox")

    @admin.action(
        permissions=["sync"], description="Synchronize approved mailbox selection"
    )
    def sync(self, request, queryset):
        self.operate(request, queryset, synchronize)

    def get_urls(self):
        return [
            path(
                "<uuid:pk>/metrics/",
                self.admin_site.admin_view(require_GET(self.performance)),
            ),
            path(
                "<uuid:pk>/history-preview/",
                self.admin_site.admin_view(require_GET(self.preview)),
            ),
            path(
                "<uuid:pk>/history-import/",
                self.admin_site.admin_view(require_POST(self.commit)),
            ),
        ] + super().get_urls()

    def performance(self, request, pk):
        return JsonResponse(
            metrics(request.user, get_object_or_404(self.get_queryset(request), pk=pk))
        )

    def preview(self, request, pk):
        return JsonResponse(
            reconcile_history(
                request.user, get_object_or_404(self.get_queryset(request), pk=pk)
            )
        )

    def commit(self, request, pk):
        try:
            return JsonResponse(
                reconcile_history(
                    request.user,
                    get_object_or_404(self.get_queryset(request), pk=pk),
                    preview_digest=request.POST.get("digest", ""),
                )
            )
        except Denied as exc:
            return JsonResponse({"error": str(exc)}, status=409)


@admin.register(m.CommunicationThread)
class ThreadAdmin(Private):
    contact_path = "contact"
    list_display = ("mailbox", "provider_id", "contact")
    search_fields = ("provider_id", "contact__address")


@admin.register(m.CommunicationMessage)
class HistoryAdmin(Private):
    contact_path = "thread__contact"
    list_display = (
        "occurred_at",
        "direction",
        "sender",
        "recipient",
        "subject",
        "delivery",
        "thread",
    )
    list_filter = ("direction", "delivery", "provenance")


@admin.register(m.ContactPermission)
class PermissionAdmin(Private):
    contact_path = "contact"
    list_display = (
        "address",
        "purpose",
        "basis",
        "verified_by",
        "expires_at",
        "revoked_at",
    )
    actions = ["revoke"]

    def has_verify_permission(self, request):
        return request.user.has_perm("communications.verify_permission")

    @admin.action(
        permissions=["verify"], description="Revoke selected contact permission"
    )
    def revoke(self, request, queryset):
        self.operate(request, queryset, policy.revoke)


@admin.register(m.Campaign)
class CampaignAdmin(Private):
    list_display = ("name", "segment", "audience_cap", "active", "approved_by")
    actions = ["activate", "pause"]
    fields = (
        "mailbox",
        "name",
        "segment",
        "objective",
        "hypothesis",
        "audience_cap",
        "sequence",
    )

    def has_activate_permission(self, request):
        return request.user.has_perm(
            "communications.activate_campaign"
        ) and self.has_view_permission(request)

    def has_add_permission(self, request):
        return self.has_activate_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_activate_permission(request) and (not obj or not obj.active)

    @admin.action(permissions=["activate"], description="Authorize selected campaign")
    def activate(self, request, queryset):
        self.operate(request, queryset, policy.activate_campaign)

    @admin.action(permissions=["activate"], description="Pause selected campaign")
    def pause(self, request, queryset):
        from apps.crm.services import lock

        for c in queryset:
            with transaction.atomic():
                lock(c.mailbox.scope)
                c.active = False
                c.save(update_fields=["active"])


@admin.register(m.MessageDraft)
class DraftAdmin(Private):
    contact_path = "contact"
    list_display = ("recipient", "subject", "purpose", "origin", "expires_at")
    actions = ["submit"]

    def has_prepare_permission(self, request):
        return request.user.has_perm("communications.prepare_draft")

    @admin.action(
        permissions=["prepare"],
        description="Run mandatory QA and submit exact draft for separate approval",
    )
    def submit(self, request, queryset):
        self.operate(
            request,
            queryset,
            lambda user, d: outbound.submit(user, d, outbound.quality_review(d)),
        )


@admin.register(m.OutboundExecution)
class ExecutionAdmin(Private):
    contact_path = "draft__contact"
    list_display = (
        "rfc_id",
        "state",
        "draft",
        "started_at",
        "provider_id",
        "accepted_at",
    )
    actions = ["approve", "release", "reconcile", "cancel", "confirm_failure"]

    def has_approve_permission(self, request):
        return request.user.has_perms(
            ["communications.approve_outbound", "governance.review_proposal"]
        )

    def has_release_permission(self, request):
        return request.user.has_perm("communications.release_outbound")

    @admin.action(
        permissions=["approve"], description="Approve the reviewed exact payload"
    )
    def approve(self, request, queryset):
        self.operate(request, queryset, outbound.approve)

    @admin.action(
        permissions=["release"], description="Release an approved transmission"
    )
    def release(self, request, queryset):
        self.operate(request, queryset, outbound.dispatch)

    @admin.action(
        permissions=["release"],
        description="Reconcile uncertain transmission against Sent",
    )
    def reconcile(self, request, queryset):
        self.operate(request, queryset, outbound.reconcile_send)

    @admin.action(permissions=["approve"], description="Cancel before provider handoff")
    def cancel(self, request, queryset):
        self.operate(request, queryset, outbound.cancel_before_start)

    @admin.action(
        permissions=["approve"], description="Confirm documented provider rejection"
    )
    def confirm_failure(self, request, queryset):
        self.operate(request, queryset, outbound.confirm_failure)


for model, box, contact, columns in (
    (
        m.MailboxSyncCursor,
        "mailbox",
        "",
        ("mailbox", "status", "phase", "history_id", "heartbeat", "completed_at"),
    ),
    (
        m.ReplyClassification,
        "message__mailbox",
        "message__thread__contact",
        ("message", "kind", "pause", "version"),
    ),
    (
        m.ChannelPolicy,
        "mailbox",
        "",
        ("mailbox", "version", "purposes", "approved_by", "expires_at"),
    ),
    (
        m.CampaignEnrollment,
        "campaign__mailbox",
        "contact",
        ("campaign", "contact", "active"),
    ),
    (
        m.CommercialExperiment,
        "campaign__mailbox",
        "",
        ("campaign", "hypothesis", "metric", "stop_condition"),
    ),
    (
        m.MessageReview,
        "draft__mailbox",
        "draft__contact",
        ("draft", "version", "passed", "payload_digest"),
    ),
    (
        m.DeliveryEvent,
        "execution__mailbox",
        "execution__draft__contact",
        ("execution", "state", "reason", "created_at"),
    ),
    (
        m.FollowUpTask,
        "previous__mailbox",
        "previous__draft__contact",
        ("previous", "due", "state", "job"),
    ),
):
    admin.site.register(
        model,
        type(
            model.__name__ + "Inspection",
            (Private,),
            {"box_path": box, "contact_path": contact, "list_display": columns},
        ),
    )
