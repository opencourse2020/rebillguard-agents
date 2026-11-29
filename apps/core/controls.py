"""Shared identifiers and audit conventions for trusted application services."""

import hashlib
import json
from uuid import uuid4

from django.core.exceptions import PermissionDenied

from .models import AuditEvent


class Denied(ValueError):
    """Arguments are stable application codes, suitable for operator output."""


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def operator(user, permission, *, synthetic=False):
    if not (
        getattr(user, "is_authenticated", False)
        and user.is_active
        and user.is_staff
        and (
            user.has_perm(permission)
            or (synthetic and user.has_perm("governance.simulate_demo"))
        )
    ):
        raise PermissionDenied("operator_denied")
    return f"user:{user.pk}"


def event(obj, operation, actor="service:p3", *, correlation=None, **metadata):
    actor_type, actor_id = actor.split(":", 1)
    AuditEvent.objects.create(
        object_type=obj._meta.model_name,
        object_id=obj.pk,
        actor_type=actor_type,
        actor_id=actor_id,
        correlation_id=correlation or getattr(obj, "correlation_id", None) or uuid4(),
        operation=operation,
        metadata=metadata,
    )
