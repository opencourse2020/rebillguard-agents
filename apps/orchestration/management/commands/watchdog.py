import json
import signal
import threading

from django.core.management.base import BaseCommand
from django.db import DatabaseError, close_old_connections

from apps.orchestration.dispatcher import dispatch
from apps.orchestration.watchdog import BATCH, inspect, pulse, reconcile


class Command(BaseCommand):
    help = "Continuously recover tasks and publish their outbox, or inspect with --dry-run."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--interval", type=int, choices=range(1, 11), default=2)

    def handle(self, dry_run, interval, **kwargs):
        if dry_run:
            return json.dumps(inspect(), sort_keys=True)
        stop = threading.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        while not stop.is_set():
            try:
                close_old_connections()
                reconcile()
                from apps.communications.scheduling import tick

                tick()
                pulse("reconciler")
                _, ok = dispatch(limit=BATCH)
                if ok:
                    pulse("dispatcher")
            except DatabaseError:
                close_old_connections()
                self.stderr.write("watchdog_database_unavailable")
            stop.wait(interval)
