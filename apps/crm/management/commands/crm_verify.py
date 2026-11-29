import json
from datetime import datetime
from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from pydantic import ValidationError

from apps.core.controls import Denied
from apps.crm import services
from apps.crm.models import Prospect, Scope
from apps.crm.schemas import Claim


class Command(BaseCommand):
    help = "Record independently reviewed evidence from an authorized source."

    def add_arguments(self, parser):
        parser.add_argument("prospect", type=UUID)
        parser.add_argument(
            "category", choices=["official", "company_page", "fixture_page"]
        )
        parser.add_argument("reference")
        parser.add_argument(
            "claim", help="Typed JSON with kind, value, state and optional published_on"
        )
        parser.add_argument("--observed", required=True, type=datetime.fromisoformat)
        parser.add_argument("--expires", type=datetime.fromisoformat)
        parser.add_argument("--actor", required=True)
        parser.add_argument("--scope", choices=Scope.values, required=True)

    def handle(
        self,
        prospect,
        category,
        reference,
        claim,
        observed,
        expires,
        actor,
        scope,
        **options,
    ):
        try:
            if timezone.is_naive(observed) or (expires and timezone.is_naive(expires)):
                raise Denied("timezone_required")
            user = get_user_model().objects.get(username=actor)
            row = services.verify_evidence(
                user,
                scope,
                prospect,
                category,
                reference,
                Claim.model_validate(json.loads(claim)),
                observed_at=observed,
                expires_at=expires,
            )
        except (
            ValueError,
            ValidationError,
            Prospect.DoesNotExist,
            get_user_model().DoesNotExist,
        ):
            raise CommandError("crm_evidence_denied_or_invalid") from None
        return str(row.pk)
