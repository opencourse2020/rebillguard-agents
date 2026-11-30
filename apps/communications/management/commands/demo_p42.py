import json

from django.core.management.base import BaseCommand

from apps.communications import demo


class Command(BaseCommand):
    help = "Run the offline P4.2 demonstration with fictitious CRM contacts and a local Gmail transport."

    def add_arguments(self, parser):
        parser.add_argument(
            "operation", choices=("start", "queue-qa", "exercise", "status")
        )
        parser.add_argument("--key", required=True)

    def handle(self, operation, key, **options):
        if operation == "start":
            return str(demo.start(key).pk)
        if operation == "queue-qa":
            return str(demo.queue_qa(key).pk)
        return json.dumps(
            demo.exercise(key) if operation == "exercise" else demo.report(key),
            sort_keys=True,
        )
