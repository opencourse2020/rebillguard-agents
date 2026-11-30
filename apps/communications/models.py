from uuid import uuid4

from django.db import models

from apps.core.models import Entity
from apps.crm.models import BusinessContact, HistoricalContact, Scope


class Purpose(models.TextChoices):
    OFFER = "requested_offer"
    INQUIRY = "inquiry_reply"
    FOLLOWUP = "follow_up"


class MailboxConnection(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    address = models.EmailField(unique=True)
    mode = models.CharField(max_length=12, default="fake")
    label = models.CharField(max_length=100)
    read_authorized = models.BooleanField(default=False)
    send_authorized = models.BooleanField(default=False)
    authorized_by = models.CharField(max_length=64, blank=True)
    # Explicit data minimization boundary for both initial and incremental sync.
    participants = models.ManyToManyField(BusinessContact, blank=True)
    identity_verified_at = models.DateTimeField(null=True)

    class Meta:
        permissions = [
            ("authorize_mailbox", "Authorize a dedicated mailbox and its participants"),
            ("inspect_mailbox", "Inspect scoped commercial correspondence"),
            ("operate_mailbox", "Synchronize and reconcile authorized mail"),
            ("verify_permission", "Document or revoke exact contact permission"),
            ("activate_campaign", "Approve channel policy and activate a campaign"),
            ("authorize_enterprise", "Authorize a separate enterprise campaign"),
            ("prepare_draft", "Prepare a governed communication draft"),
            ("approve_outbound", "Approve the exact outbound message"),
            ("release_outbound", "Dispatch or reconcile an approved transmission"),
        ]


class MailboxSyncCursor(Entity):
    mailbox = models.OneToOneField(
        MailboxConnection, on_delete=models.PROTECT, related_name="cursor"
    )
    history_id = models.CharField(max_length=64, blank=True)
    snapshot_id = models.CharField(max_length=64, blank=True)
    page_token = models.CharField(max_length=500, blank=True)
    phase = models.CharField(max_length=16, default="initial")
    status = models.CharField(max_length=32, default="new")
    heartbeat = models.DateTimeField(null=True)
    completed_at = models.DateTimeField(null=True)
    selection_digest = models.CharField(max_length=64, blank=True)


class CommunicationThread(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    contact = models.ForeignKey(BusinessContact, on_delete=models.PROTECT)
    provider_id = models.CharField(max_length=160)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "provider_id"], name="comm_thread_identity"
            )
        ]


class CommunicationMessage(Entity):
    thread = models.ForeignKey(
        CommunicationThread, on_delete=models.PROTECT, related_name="messages"
    )
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    provider_id = models.CharField(max_length=160)
    rfc_id = models.CharField(max_length=255, blank=True)
    direction = models.CharField(max_length=10)
    sender = models.EmailField()
    recipient = models.EmailField()
    subject = models.CharField(max_length=200)
    summary = models.CharField(max_length=1000, blank=True)
    references = models.JSONField(default=list)
    occurred_at = models.DateTimeField()
    purpose = models.CharField(max_length=32, default="history")
    campaign = models.ForeignKey("Campaign", null=True, on_delete=models.PROTECT)
    delivery = models.CharField(max_length=24, default="unknown")
    provenance = models.CharField(max_length=32)
    correlation_id = models.UUIDField(default=uuid4)
    history = models.ForeignKey(HistoricalContact, null=True, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "provider_id"], name="comm_message_identity"
            )
        ]


class PendingDeliveryReport(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    provider_id = models.CharField(max_length=160)
    original_id = models.CharField(max_length=255)
    fields = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "provider_id"], name="comm_pending_dsn"
            )
        ]


class ReplyClassification(Entity):
    message = models.OneToOneField(
        CommunicationMessage, on_delete=models.PROTECT, related_name="classification"
    )
    kind = models.CharField(max_length=32)
    pause = models.BooleanField(default=False)
    reviewed_by = models.CharField(max_length=64, blank=True)
    review_reference = models.CharField(max_length=160, blank=True)
    reviewed_at = models.DateTimeField(null=True)
    version = models.CharField(max_length=24, default="inbox-p42-v1")


class ChannelPolicy(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    purposes = models.JSONField(default=list)
    legal_sender = models.CharField(max_length=100)
    postal_address = models.CharField(max_length=220)
    unsubscribe_address = models.EmailField()
    disclosure = models.CharField(max_length=120)
    approved_by = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    fingerprint = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "version"], name="comm_policy_version"
            )
        ]


class ContactPermission(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    contact = models.ForeignKey(BusinessContact, on_delete=models.PROTECT)
    address = models.EmailField()
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    basis = models.CharField(max_length=24)
    evidence_reference = models.CharField(max_length=160)
    thread = models.ForeignKey(CommunicationThread, null=True, on_delete=models.PROTECT)
    verified_by = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)
    fingerprint = models.CharField(max_length=64)


class SequenceDefinition(Entity):
    name = models.CharField(max_length=100)
    max_followups = models.PositiveSmallIntegerField(default=2)
    minimum_business_days = models.PositiveSmallIntegerField(default=4)


class SequenceStep(Entity):
    sequence = models.ForeignKey(SequenceDefinition, on_delete=models.PROTECT)
    number = models.PositiveSmallIntegerField()
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    business_days = models.PositiveSmallIntegerField(default=4)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["sequence", "number"], name="comm_sequence_step"
            )
        ]


class Campaign(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    name = models.CharField(max_length=100)
    objective = models.CharField(max_length=200)
    hypothesis = models.CharField(max_length=200)
    segment = models.CharField(max_length=16, default="smb")
    audience_cap = models.PositiveSmallIntegerField(default=5)
    sequence = models.ForeignKey(
        SequenceDefinition, null=True, on_delete=models.PROTECT
    )
    policy = models.ForeignKey(ChannelPolicy, null=True, on_delete=models.PROTECT)
    active = models.BooleanField(default=False)
    approved_by = models.CharField(max_length=64, blank=True)
    enterprise_by = models.CharField(max_length=64, blank=True)
    fingerprint = models.CharField(max_length=64, blank=True)


class CampaignEnrollment(Entity):
    campaign = models.ForeignKey(
        Campaign, on_delete=models.PROTECT, related_name="enrollments"
    )
    contact = models.ForeignKey(BusinessContact, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["campaign", "contact"], name="comm_campaign_enrollment"
            )
        ]


class CommercialExperiment(Entity):
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT)
    hypothesis = models.CharField(max_length=200)
    metric = models.CharField(max_length=80)
    stop_condition = models.CharField(max_length=200)


class MessageDraft(Entity):
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    permission = models.ForeignKey(ContactPermission, on_delete=models.PROTECT)
    campaign = models.ForeignKey(Campaign, null=True, on_delete=models.PROTECT)
    parent = models.ForeignKey(
        CommunicationMessage, null=True, on_delete=models.PROTECT
    )
    contact = models.ForeignKey(BusinessContact, on_delete=models.PROTECT)
    policy = models.ForeignKey(ChannelPolicy, on_delete=models.PROTECT)
    sender = models.EmailField()
    recipient = models.EmailField()
    purpose = models.CharField(max_length=24, choices=Purpose.choices)
    subject = models.CharField(max_length=200)
    body = models.TextField()
    evidence_refs = models.JSONField(default=list)
    origin = models.CharField(max_length=64)
    expires_at = models.DateTimeField()
    correlation_id = models.UUIDField(default=uuid4)
    # An immutable business intent survives re-drafting, approval and worker retries.
    logical_key = models.CharField(max_length=64)


class MessageReview(Entity):
    draft = models.ForeignKey(MessageDraft, on_delete=models.PROTECT)
    version = models.CharField(max_length=24, default="qa-p42-v1")
    payload_digest = models.CharField(max_length=64)
    checks = models.JSONField()
    passed = models.BooleanField()
    actor = models.CharField(max_length=64)


class OutboundExecution(Entity):
    draft = models.ForeignKey(MessageDraft, on_delete=models.PROTECT)
    proposal = models.OneToOneField(
        "governance.ActionProposal", on_delete=models.PROTECT
    )
    review = models.ForeignKey(MessageReview, on_delete=models.PROTECT)
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    logical_key = models.CharField(max_length=64)
    rfc_id = models.CharField(max_length=255, unique=True)
    state = models.CharField(max_length=24, default="prepared")
    reservation = models.UUIDField(null=True)
    reserved_at = models.DateTimeField(null=True)
    started_at = models.DateTimeField(null=True)
    provider_id = models.CharField(max_length=160, blank=True)
    provider_thread = models.CharField(max_length=160, blank=True)
    accepted_at = models.DateTimeField(null=True)
    message = models.ForeignKey(
        CommunicationMessage, null=True, on_delete=models.PROTECT
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["mailbox", "logical_key"],
                name="comm_logical_transmission",
                condition=~models.Q(state__in=["cancelled", "definitively_failed"]),
            )
        ]


class DeliveryEvent(Entity):
    execution = models.ForeignKey(
        OutboundExecution, on_delete=models.PROTECT, related_name="events"
    )
    state = models.CharField(max_length=32)
    reason = models.CharField(max_length=64)


class FollowUpTask(Entity):
    requested_by = models.CharField(max_length=64)
    next_check_at = models.DateTimeField(null=True)
    previous = models.ForeignKey(OutboundExecution, on_delete=models.PROTECT)
    step = models.ForeignKey(SequenceStep, on_delete=models.PROTECT)
    due = models.DateTimeField()
    state = models.CharField(max_length=20, default="scheduled")
    execution = models.OneToOneField(
        OutboundExecution, null=True, on_delete=models.PROTECT, related_name="followup"
    )
    draft = models.OneToOneField(
        MessageDraft, null=True, on_delete=models.PROTECT, related_name="followup"
    )
    job = models.OneToOneField(
        "orchestration.AgentTask", null=True, on_delete=models.PROTECT
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["previous", "step"], name="comm_followup_step"
            )
        ]


class CommunicationJob(Entity):
    task = models.OneToOneField(
        "orchestration.AgentTask",
        on_delete=models.PROTECT,
        related_name="communication_job",
    )
    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    permission = models.ForeignKey(
        ContactPermission, null=True, on_delete=models.PROTECT
    )
    campaign = models.ForeignKey(Campaign, null=True, on_delete=models.PROTECT)
    message = models.ForeignKey(
        CommunicationMessage, null=True, on_delete=models.PROTECT
    )
    draft = models.ForeignKey(MessageDraft, null=True, on_delete=models.PROTECT)
    result_draft = models.ForeignKey(
        MessageDraft, null=True, on_delete=models.PROTECT, related_name="producing_jobs"
    )
    input_digest = models.CharField(max_length=64)


class MockProviderReceipt(Entity):
    """Synthetic provider-side state, committed independently from the worker's receipt."""

    mailbox = models.ForeignKey(MailboxConnection, on_delete=models.PROTECT)
    rfc_id = models.CharField(max_length=255)
    provider_id = models.CharField(max_length=160)
    provider_thread = models.CharField(max_length=160)
    wire_digest = models.CharField(max_length=64)
    # Deliberately no uniqueness on RFC ID: detect accidental double submission.
