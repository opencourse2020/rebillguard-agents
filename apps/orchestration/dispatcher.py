import uuid
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError

from .models import OutboxEvent
from .services import LEASE
from .tasks import execute


@transaction.atomic
def reserve():
    now = timezone.now()
    event = (
        OutboxEvent.objects.select_for_update(skip_locked=True)
        .filter(
            Q(state="pending") | Q(state="sending", lease_until__lte=now),
            due__lte=now,
            topic="task.execute",
            schema_version=1,
        )
        .order_by("due")
        .first()
    )
    if event:
        event.lease_token = uuid.uuid4()
        event.lease_until = now + LEASE
        event.state = "sending"
        event.attempts += 1
        event.save()
    return event


def dispatch(limit=100):
    sent = 0
    while sent < limit and (event := reserve()):
        owned = OutboxEvent.objects.filter(
            pk=event.id, state="sending", lease_token=event.lease_token
        )
        try:
            execute.apply_async(args=[str(event.task_id)], retry=False)
        except (OperationalError, RedisError, OSError):
            owned.update(
                state="pending",
                lease_token=None,
                lease_until=None,
                error_code="broker_unavailable",
                due=timezone.now()
                + timedelta(seconds=min(30, 2 ** min(event.attempts, 5))),
            )
            return sent, False
        owned.update(
            state="sent",
            sent_at=timezone.now(),
            lease_token=None,
            lease_until=None,
            error_code="",
        )
        sent += 1
    return sent, True
