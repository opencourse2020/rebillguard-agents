from django.contrib import admin
from django.db import connection, DatabaseError
from django.http import JsonResponse
from django.urls import path
from django.conf import settings
from redis import Redis, RedisError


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
    return JsonResponse(
        {"database": db, "broker": redis}, status=200 if db and redis else 503
    )


urlpatterns = [
    path("health/live/", live),
    path("health/ready/", ready),
    path("admin/", admin.site.urls),
]
