import json

from django.core.management.base import BaseCommand

from workflows.p3_demo import exercise, start, status


class Command(BaseCommand):
    help = "Run the isolated P3 offline financial and memory fixtures."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=["start", "exercise", "status"])
        parser.add_argument("--key", required=True)

    def handle(self, operation, key, **kwargs):
        if len(key) > 65:
            raise ValueError("demo_key_too_long")
        if operation == "start":
            return str(start(key).pk)
        return json.dumps(
            (exercise if operation == "exercise" else status)(key), sort_keys=True
        )
