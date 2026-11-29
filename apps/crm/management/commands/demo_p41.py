import json

from django.core.management.base import BaseCommand

from apps.crm import demo, workflow
from apps.crm.models import ResearchBatch, Scope


class Command(BaseCommand):
    help = "Queue or inspect the offline P4.1 demonstration."

    def add_arguments(self, parser):
        parser.add_argument("operation", choices=["start", "status"])
        parser.add_argument("--key", required=True)

    def handle(self, operation, key, **options):
        if operation == "start":
            return str(demo.start(key).pk)
        return json.dumps(
            workflow.status(ResearchBatch.objects.get(key=key, scope=Scope.SYNTHETIC)),
            sort_keys=True,
        )
