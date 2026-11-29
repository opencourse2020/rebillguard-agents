from django.contrib.postgres.fields import ArrayField
from django.db import models

from apps.core.models import Entity


class Scope(models.TextChoices):
    SYNTHETIC = "synthetic-prospecting"
    PUBLIC = "public-prospecting"


class Lifecycle(models.TextChoices):
    DISCOVERED = "discovered"
    PENDING = "research_pending"
    RESEARCHED = "researched"
    QUALIFIED = "qualified"
    READY = "outreach_ready"
    REVIEW = "needs_review"
    REJECTED = "not_qualified"
    SUPPRESSED = "suppressed"
    CONTACTED = "previously_contacted"
    ARCHIVED = "archived"


class Prospect(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    legal_name = models.CharField(max_length=160)
    trading_name = models.CharField(blank=True, max_length=160)
    normalized_name = models.CharField(max_length=160)
    domain = models.CharField(blank=True, max_length=253)
    country = models.CharField(blank=True, max_length=2)
    region = models.CharField(blank=True, max_length=32)
    city = models.CharField(blank=True, max_length=80)
    status = models.CharField(
        max_length=24, choices=Lifecycle.choices, default=Lifecycle.DISCOVERED
    )
    score = models.PositiveSmallIntegerField(null=True)
    priority = models.CharField(max_length=1, blank=True)
    qualification_version = models.CharField(max_length=32, blank=True)
    last_verified_at = models.DateTimeField(null=True)
    completeness = models.PositiveSmallIntegerField(default=0)
    identity_conflict = models.BooleanField(default=False)
    facts = models.JSONField(default=dict)

    class Meta:
        indexes = [
            models.Index(fields=["scope", "normalized_name"]),
            models.Index(fields=["scope", "status"]),
        ]
        permissions = [
            ("operate_research", "Import companies and run approved research"),
            (
                "verify_prospect",
                "Verify public prospect evidence and review duplicates",
            ),
            ("manage_suppression", "Record commercial suppressions"),
            ("import_history", "Import historical contact events"),
        ]


class Identifier(Entity):
    prospect = models.ForeignKey(
        Prospect, on_delete=models.PROTECT, related_name="identifiers"
    )
    scope = models.CharField(max_length=30, choices=Scope.choices)
    kind = models.CharField(max_length=16)
    value = models.CharField(max_length=253)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "kind", "value"], name="crm_scoped_identity"
            )
        ]


class Source(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    category = models.CharField(max_length=20)
    reference = models.CharField(max_length=480)
    rights = models.CharField(max_length=24)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "category", "reference"], name="crm_source_identity"
            )
        ]


class CandidateRecord(Entity):
    source = models.ForeignKey(Source, on_delete=models.PROTECT)
    key = models.CharField(max_length=96)
    payload = models.JSONField()
    aliases = ArrayField(models.CharField(max_length=160), default=list)
    digest = models.CharField(max_length=64)
    prospect = models.ForeignKey(Prospect, null=True, on_delete=models.PROTECT)
    outcome = models.CharField(max_length=16)
    matches = models.ManyToManyField(Prospect, related_name="candidate_conflicts")
    resolved_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "key"], name="crm_source_record")
        ]


class ResearchBatch(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    key = models.SlugField(max_length=60)
    objective = models.CharField(max_length=240)
    market = models.CharField(max_length=100)
    constraints = models.JSONField(default=dict)
    input_digest = models.CharField(max_length=64)
    approved_by = models.CharField(max_length=64)
    mandate = models.ForeignKey(
        "finance.StandingMandate", on_delete=models.PROTECT, null=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["scope", "key"], name="crm_batch_key")
        ]


class BatchCandidate(Entity):
    batch = models.ForeignKey(
        ResearchBatch, on_delete=models.PROTECT, related_name="candidates"
    )
    record = models.ForeignKey(CandidateRecord, on_delete=models.PROTECT)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["batch", "record"], name="crm_batch_record")
        ]


class ResearchTask(Entity):
    batch = models.ForeignKey(
        ResearchBatch, on_delete=models.PROTECT, related_name="jobs"
    )
    prospect = models.ForeignKey(Prospect, on_delete=models.PROTECT, null=True)
    phase = models.CharField(max_length=16)
    task = models.OneToOneField(
        "orchestration.AgentTask", on_delete=models.PROTECT, related_name="crm_job"
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["batch", "prospect", "phase"],
                name="crm_batch_work",
                nulls_distinct=False,
            )
        ]


class ProofState(models.TextChoices):
    VERIFIED = "verified"
    OBSERVED = "observed"
    INFERRED = "inferred"
    UNKNOWN = "unknown"
    CONTRADICTED = "contradicted"
    STALE = "stale"


class Evidence(Entity):
    prospect = models.ForeignKey(
        Prospect, on_delete=models.PROTECT, related_name="evidence"
    )
    source = models.ForeignKey(Source, on_delete=models.PROTECT)
    claim = models.CharField(max_length=32)
    value = models.JSONField(null=True)
    state = models.CharField(max_length=16, choices=ProofState.choices)
    observed_at = models.DateTimeField()
    published_on = models.DateField(null=True)
    expires_at = models.DateTimeField()
    excerpt = models.CharField(max_length=400, blank=True)
    content_digest = models.CharField(max_length=64)
    sensitivity = models.CharField(max_length=32)
    research = models.ForeignKey(ResearchTask, on_delete=models.PROTECT, null=True)
    recorded_by = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["prospect", "content_digest"], name="crm_evidence_digest"
            )
        ]
        indexes = [models.Index(fields=["prospect", "claim", "expires_at"])]


class BusinessContact(Entity):
    prospect = models.ForeignKey(
        Prospect, on_delete=models.PROTECT, related_name="contacts"
    )
    address = models.CharField(max_length=254)
    channel = models.CharField(max_length=16)
    department = models.CharField(max_length=80, blank=True)
    proof = models.ForeignKey(Evidence, on_delete=models.PROTECT)
    delivery = models.CharField(max_length=16, default="unknown")

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["prospect", "address"], name="crm_contact_identity"
            )
        ]


class Assessment(Entity):
    prospect = models.ForeignKey(
        Prospect, on_delete=models.PROTECT, related_name="assessments"
    )
    research = models.ForeignKey(ResearchTask, on_delete=models.PROTECT, null=True)
    input_digest = models.CharField(max_length=64)
    policy_version = models.CharField(max_length=32)
    assessed_by = models.CharField(max_length=64)
    score = models.PositiveSmallIntegerField()
    priority = models.CharField(max_length=1)
    components = models.JSONField()
    evidence_ids = models.JSONField()
    blockers = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["prospect", "research", "input_digest"],
                name="crm_assessed_snapshot",
                nulls_distinct=False,
            )
        ]


class Verification(Entity):
    assessment = models.ForeignKey(Assessment, on_delete=models.PROTECT)
    research = models.ForeignKey(ResearchTask, on_delete=models.PROTECT, null=True)
    actor = models.CharField(max_length=64)
    verdict = models.CharField(max_length=24)
    reasons = models.JSONField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["assessment", "actor", "verdict"],
                name="crm_verification_result",
            )
        ]


class StatusEvent(Entity):
    prospect = models.ForeignKey(
        Prospect, on_delete=models.PROTECT, related_name="status_events"
    )
    previous = models.CharField(max_length=24, blank=True)
    current = models.CharField(max_length=24)
    reason = models.CharField(max_length=64)
    actor = models.CharField(max_length=64)


class HistoricalContact(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    source = models.ForeignKey(Source, on_delete=models.PROTECT)
    prospect = models.ForeignKey(Prospect, on_delete=models.PROTECT, null=True)
    address = models.CharField(max_length=254, blank=True)
    company = models.CharField(max_length=160, blank=True)
    normalized_company = models.CharField(max_length=160, blank=True, db_index=True)
    domain = models.CharField(max_length=253, blank=True)
    communicated_on = models.DateField(null=True)
    medium = models.CharField(max_length=24)
    external_reference = models.CharField(max_length=160, blank=True)
    delivery = models.CharField(max_length=20)
    reply = models.CharField(max_length=20)
    opt_out = models.BooleanField(null=True)
    notes = models.CharField(max_length=240, blank=True)
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "digest"], name="crm_history_digest"
            )
        ]


class Suppression(Entity):
    scope = models.CharField(max_length=30, choices=Scope.choices)
    kind = models.CharField(max_length=16)
    target = models.CharField(max_length=254)
    reason = models.CharField(max_length=24)
    actor = models.CharField(max_length=64)
    history = models.ForeignKey(HistoricalContact, on_delete=models.PROTECT, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["scope", "kind", "target", "reason"],
                name="crm_suppression_identity",
            )
        ]
