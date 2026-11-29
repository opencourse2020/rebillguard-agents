from django.db import models
from django.db.models import Q

from apps.core.models import Entity


def money(**kwargs):
    return models.DecimalField(max_digits=24, decimal_places=10, **kwargs)


class BudgetAccount(Entity):
    scope = models.SlugField()
    synthetic = models.BooleanField()
    objective = models.ForeignKey(
        "core.BusinessObjective", null=True, on_delete=models.PROTECT
    )
    authorized_by = models.CharField(max_length=64)
    active = models.BooleanField(default=False)
    incident = models.BooleanField(default=False)
    expires_at = models.DateTimeField()
    capital = money()
    daily = money()
    monthly = money()
    routine_task = money()
    advanced_task = money()
    role_caps = models.JSONField(default=dict)
    tier_caps = models.JSONField(default=dict)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["scope", "synthetic"], name="budget_scope"),
            models.UniqueConstraint(
                fields=["synthetic"],
                condition=Q(synthetic=False),
                name="one_real_capital_pool",
            ),
            models.CheckConstraint(
                condition=Q(
                    capital__gte=0,
                    daily__gte=0,
                    monthly__gte=0,
                    routine_task__gte=0,
                    advanced_task__gte=0,
                ),
                name="positive_budget_limits",
            ),
        ]
        permissions = [
            ("authorize_capital", "Confirm financial authority and activate budgets"),
            ("reconcile_charge", "Reconcile provider charges"),
        ]


class ProviderRequest(Entity):
    # This row is also the reservation. One provider request owns one commitment.
    account = models.ForeignKey(
        BudgetAccount, on_delete=models.PROTECT, related_name="requests"
    )
    task = models.ForeignKey("orchestration.AgentTask", on_delete=models.PROTECT)
    root = models.ForeignKey("orchestration.AgentRun", on_delete=models.PROTECT)
    attempt = models.PositiveIntegerField()
    invocation = models.UUIDField()
    parent_invocation = models.UUIDField(null=True)
    sequence = models.PositiveIntegerField()
    correlation_id = models.UUIDField(db_index=True)
    proposal = models.ForeignKey(
        "governance.ActionProposal", null=True, on_delete=models.PROTECT
    )
    standing_decision = models.OneToOneField(
        "StandingDecision", null=True, on_delete=models.PROTECT
    )
    role = models.CharField(max_length=48)
    tier = models.CharField(max_length=16)
    model = models.CharField(max_length=80)
    provider = models.CharField(max_length=24)
    pricing_version = models.CharField(max_length=64)
    rates = models.JSONField()
    body_digest = models.CharField(max_length=64)
    receipt_key_hash = models.CharField(max_length=64)
    short_context = models.PositiveIntegerField(default=16384)
    max_input = models.PositiveIntegerField()
    max_output = models.PositiveIntegerField()
    reserved = money()
    cost = money(null=True)
    state = models.CharField(max_length=16, db_index=True, default="reserved")
    dispatched_at = models.DateTimeField(null=True)
    received_at = models.DateTimeField(null=True)
    observed_at = models.DateTimeField(null=True)
    settled_at = models.DateTimeField(null=True)
    provider_response_id = models.CharField(max_length=128, blank=True)
    usage = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task", "attempt", "invocation", "sequence"],
                name="request_sequence",
            ),
            models.UniqueConstraint(
                fields=["account", "provider_response_id"],
                condition=~Q(provider_response_id=""),
                name="response_once",
            ),
            models.CheckConstraint(
                condition=Q(reserved__gt=0) & (Q(cost__isnull=True) | Q(cost__gte=0)),
                name="valid_commitment",
            ),
            models.CheckConstraint(
                condition=Q(proposal__isnull=False, standing_decision__isnull=True)
                | Q(proposal__isnull=True, standing_decision__isnull=False),
                name="one_inference_authority",
            ),
        ]
        indexes = [models.Index(fields=["account", "state", "settled_at"])]


class LedgerEntry(Entity):
    request = models.ForeignKey(
        ProviderRequest, on_delete=models.PROTECT, related_name="entries"
    )
    kind = models.CharField(max_length=24)
    amount = money()
    actor = models.CharField(max_length=64)
    reference = models.CharField(max_length=96, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["request", "kind"], name="once_per_financial_transition"
            )
        ]


class InputBound(Entity):
    """Independent attestation of a full provider-formatted input for one exact wire body."""

    scope = models.SlugField()
    reference = models.SlugField(unique=True, max_length=64)
    body_digest = models.CharField(max_length=64)
    model = models.CharField(max_length=80)
    pricing_version = models.CharField(max_length=64)
    max_input = models.PositiveIntegerField()
    verified_by = models.CharField(max_length=64)
    expires_at = models.DateTimeField()

    class Meta:
        permissions = [
            ("certify_input", "Independently verify full provider token bounds")
        ]


class StandingMandate(Entity):
    account = models.ForeignKey(
        BudgetAccount, on_delete=models.PROTECT, related_name="mandates"
    )
    policy = models.ForeignKey("governance.PolicyVersion", on_delete=models.PROTECT)
    version = models.PositiveIntegerField()
    supersedes = models.OneToOneField("self", null=True, on_delete=models.PROTECT)
    owner = models.CharField(max_length=64)
    approved_at = models.DateTimeField()
    effective_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    terms = models.JSONField()
    content_digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["account", "version"], name="standing_account_version"
            ),
            models.CheckConstraint(
                condition=Q(expires_at__gt=models.F("effective_at")),
                name="standing_validity_period",
            ),
        ]
        permissions = [
            ("manage_mandate", "Activate, replace or revoke a standing mandate")
        ]


class MandateClosure(Entity):
    mandate = models.OneToOneField(
        StandingMandate, on_delete=models.PROTECT, related_name="closure"
    )
    reason = models.CharField(
        max_length=16, choices=[("revoked", "Revoked"), ("superseded", "Superseded")]
    )
    actor = models.CharField(max_length=64)


class MandateTask(Entity):
    task = models.OneToOneField(
        "orchestration.AgentTask",
        on_delete=models.PROTECT,
        related_name="standing_assignment",
    )
    mandate = models.ForeignKey(StandingMandate, on_delete=models.PROTECT)


class CountAttempt(Entity):
    """Committed before a count transport can see the request, even when its response is lost."""

    mandate = models.ForeignKey(StandingMandate, on_delete=models.PROTECT)
    task = models.ForeignKey("orchestration.AgentTask", on_delete=models.PROTECT)
    root = models.ForeignKey("orchestration.AgentRun", on_delete=models.PROTECT)
    attempt = models.PositiveIntegerField()
    invocation = models.UUIDField()
    sequence = models.PositiveIntegerField()
    role = models.CharField(max_length=48)
    role_version = models.PositiveIntegerField()
    classification = models.CharField(max_length=32)
    model = models.CharField(max_length=80)
    wire_digest = models.CharField(max_length=64)
    projection_digest = models.CharField(max_length=64)
    method = models.CharField(max_length=64)
    pricing_version = models.CharField(max_length=64)
    fee_version = models.CharField(max_length=64)
    receipt_hash = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["task", "attempt", "invocation", "sequence"],
                name="one_count_per_wire",
            )
        ]
        indexes = [models.Index(fields=["mandate", "created_at"])]


class TokenCountEvidence(Entity):
    count = models.OneToOneField(CountAttempt, on_delete=models.PROTECT)
    input_tokens = models.PositiveIntegerField()
    margin = models.PositiveIntegerField()
    provider_reference = models.CharField(max_length=128, blank=True)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(input_tokens__gt=0, margin__gt=0),
                name="positive_count_evidence",
            )
        ]


class StandingDecision(Entity):
    mandate = models.ForeignKey(StandingMandate, on_delete=models.PROTECT)
    evidence = models.OneToOneField(TokenCountEvidence, on_delete=models.PROTECT)
    wire_digest = models.CharField(max_length=64)
    mandate_digest = models.CharField(max_length=64)
    maximum = money()
