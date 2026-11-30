from datetime import date
from decimal import InvalidOperation
from getpass import getpass
from uuid import UUID

from django.contrib.auth import authenticate
from django.core.exceptions import PermissionDenied
from django.core.management.base import BaseCommand, CommandError

from apps.agents.limits import Fault
from apps.core.controls import Denied, operator
from apps.finance import mandates, pilot
from apps.finance.models import StandingMandate
from apps.governance import services as policy


class Command(BaseCommand):
    help = "Operate the isolated one-task pilot. Only enqueue schedules provider work."

    def add_arguments(self, parser):
        parser.add_argument(
            "action",
            choices=(
                "review",
                "activate",
                "preflight",
                "enqueue",
                "report",
                "revoke",
                "stop",
            ),
        )
        parser.add_argument("--user", required=True)
        parser.add_argument("--mandate", type=UUID)
        parser.add_argument("--period-start", type=date.fromisoformat)
        parser.add_argument("--period-end", type=date.fromisoformat)
        for name in ("expenses", "revenue", "remaining", "capital-cap", "allocation"):
            parser.add_argument("--" + name)

    def handle(self, action, user, mandate, **options):
        actor = authenticate(username=user, password=getpass("Local owner password: "))
        try:
            operator(actor, "finance.authorize_capital")
            if action == "stop":
                policy.switch(actor, True)
                return "Global stop active"
            if action in {"review", "activate"}:
                facts = {
                    k: options[k]
                    for k in (
                        "period_start",
                        "period_end",
                        "expenses",
                        "revenue",
                        "remaining",
                        "capital_cap",
                        "allocation",
                    )
                }
                if None in facts.values():
                    raise Denied("all_original_financial_facts_required")
                terms = pilot.review(**facts)
                self.stdout.write(
                    f"Review original financial facts {facts}. One synthetic task, at most two GPT-6 Luna requests, 512 output tokens each, up to 24 hours, total USD {terms.aggregate}."
                )
                if action == "review":
                    return "Proposal only"
                if (
                    input("Type AUTHORIZE ONE TASK to activate: ")
                    != "AUTHORIZE ONE TASK"
                ):
                    raise Denied("owner_confirmation_required")
                return str(pilot.activate(actor, **facts).pk)
            m = (
                StandingMandate.objects.select_related("account")
                .filter(pk=mandate, terms__single_smoke=True, account__synthetic=False)
                .first()
            )
            if m is None:
                raise Denied("missing_smoke_authority")
            mandates.owner(actor, m.account)
            if action == "revoke":
                mandates.revoke(actor, m)
                return "Mandate revoked"
            if action == "report":
                return pilot.report(m)
            if action == "enqueue":
                return str(pilot.enqueue(actor, m).pk)
            pilot.preflight(m)
            return "Preflight passed for gpt-6-luna / low. Account model access remains unverified."
        except (PermissionDenied, Denied, Fault, InvalidOperation) as exc:
            raise CommandError(str(exc)) from None
