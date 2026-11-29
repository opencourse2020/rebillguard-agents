from django.conf import settings
from django.contrib import admin
from django.contrib.admin.views.decorators import staff_member_required
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.urls import path
from redis import Redis, RedisError

from apps.governance.views import decide
from apps.orchestration.watchdog import heartbeats, inspect


def live(request):
    return JsonResponse({"live": True})


def ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            db = cursor.fetchone() == (1,)
    except DatabaseError:
        db = False
    try:
        with Redis.from_url(
            settings.CELERY_BROKER_URL, socket_connect_timeout=2, socket_timeout=2
        ) as broker:
            redis = broker.ping()
    except RedisError:
        redis = False
    try:
        pulses = heartbeats() if db else {}
    except DatabaseError:
        pulses = {}
    status = {
        "database": db,
        "broker": bool(redis),
        **{name: bool(pulses.get(name)) for name in ("dispatcher", "reconciler")},
    }
    return JsonResponse(status, status=200 if all(status.values()) else 503)


@staff_member_required
def operations(request):
    return JsonResponse(inspect())


urlpatterns = [
    path("health/live/", live),
    path("ops/status/", operations),
    path("ops/proposals/<uuid:pk>/<slug:verb>/", decide),
    path("health/ready/", ready),
    path("admin/", admin.site.urls),
]
