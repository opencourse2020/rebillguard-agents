from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from pydantic import ValidationError

from apps.core.controls import Denied
from apps.crm import imports, services, workflow
from apps.crm.models import Scope

ADAPTERS = {
    "csv": imports.CSVDiscovery,
    "fmcsa": imports.FMCSAFile,
    "approved_seed": imports.ApprovedSeeds,
}


class Command(BaseCommand):
    help = (
        "Import an operator-approved bounded CRM file or schedule its research batch."
    )

    def add_arguments(self, parser):
        parser.add_argument("kind", choices=[*ADAPTERS, "history"])
        parser.add_argument("file", type=Path)
        parser.add_argument("--actor", required=True, help="Operator username")
        parser.add_argument("--scope", choices=Scope.values, required=True)
        parser.add_argument(
            "--reference", required=True, help="Stable import: reference"
        )
        parser.add_argument("--batch")
        parser.add_argument("--objective")
        parser.add_argument("--market")

    def handle(
        self,
        kind,
        file,
        actor,
        scope,
        reference,
        batch=None,
        objective=None,
        market=None,
        **options,
    ):
        try:
            user = get_user_model().objects.get(username=actor)
            if not reference.startswith("import:") or file.stat().st_size > 8_000_000:
                raise Denied("invalid_import_reference_or_size")
            with file.open(encoding="utf-8-sig", newline="") as stream:
                if kind == "history":
                    if batch:
                        raise Denied("history_cannot_schedule_research")
                    return str(
                        services.ingest_history(
                            user, scope, reference, imports.history_rows(stream)
                        )
                    )
                provider = ADAPTERS[kind](stream)
                if batch:
                    if not (objective and market):
                        raise Denied("approved_objective_required")
                    return str(
                        workflow.schedule(
                            user,
                            scope,
                            {
                                "key": batch,
                                "objective": objective,
                                "market": market,
                            },
                            kind,
                            reference,
                            provider,
                        ).pk
                    )
                return str(len(services.ingest(user, scope, kind, reference, provider)))
        except (
            OSError,
            UnicodeError,
            Denied,
            ValidationError,
            get_user_model().DoesNotExist,
        ):
            raise CommandError("crm_import_denied_or_invalid") from None
