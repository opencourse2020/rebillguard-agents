import os

from celery import Celery
from celery.signals import heartbeat_sent

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
app = Celery("raos")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@heartbeat_sent.connect
def pilot_worker_pulse(sender, **kwargs):
    if (
        os.getenv("RAOS_PILOT") == "single-standing"
        and sender.eventer.hostname == "celery@pilot-worker"
    ):
        from django.db import DatabaseError, close_old_connections

        from apps.orchestration.watchdog import pulse

        try:
            close_old_connections()
            pulse("pilot-worker")
        except DatabaseError:
            close_old_connections()
