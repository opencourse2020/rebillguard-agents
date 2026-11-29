import uuid

from django.db import models


class Entity(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        abstract = True


class BusinessObjective(Entity):
    key = models.SlugField(unique=True)
    target_amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="USD")
    capital_cap = models.DecimalField(max_digits=12, decimal_places=2)
    capital_remaining = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    period_start = models.DateField(null=True)
    period_end = models.DateField(null=True)
    status = models.CharField(
        max_length=20,
        choices=[("unconfirmed", "Unconfirmed"), ("confirmed", "Owner confirmed")],
        default="unconfirmed",
    )
    first_review_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    subsequent_review_price = models.DecimalField(
        max_digits=12, decimal_places=2, default=99
    )
    collected_revenue = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    existing_expenses = models.DecimalField(max_digits=12, decimal_places=2, null=True)
    confirmed_by = models.CharField(max_length=64, blank=True)
    confirmed_at = models.DateTimeField(null=True)
    version = models.PositiveIntegerField(default=1)


class AuditEvent(Entity):
    actor_type = models.CharField(max_length=32, default="service")
    actor_id = models.CharField(max_length=64, default="p1")
    operation = models.CharField(max_length=48)
    object_type = models.CharField(max_length=32, default="task")
    object_id = models.UUIDField(db_index=True)
    correlation_id = models.UUIDField(db_index=True)
    metadata = models.JSONField(default=dict)
