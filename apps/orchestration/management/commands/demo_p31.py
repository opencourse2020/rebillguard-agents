import json

from django.core.management.base import BaseCommand, CommandError

from workflows.p31_demo import exercise, start, status


class Command(BaseCommand):
    help = "Run the synthetic standing mandate demonstration."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=["start", "status", "exercise"])
        parser.add_argument("--key", required=True)

    def handle(self, operation, key, **options):
        if len(key) > 64:
            raise CommandError("demo_key_too_long")
        if operation == "start":
            return str(start(key).pk)
        return json.dumps(
            (status if operation == "status" else exercise)(key), sort_keys=True
        )
