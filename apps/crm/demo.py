from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.finance import mandates
from apps.finance.models import BudgetAccount
from apps.finance.services import EXAMPLES, authorize
from apps.governance import services as policy
from apps.governance.models import ActivePolicy

from . import commercial_memory, fixture
from .models import ResearchBatch, Scope
from .services import ingest_history
from .workflow import schedule


@transaction.atomic
def start(key):
    from apps.agents.roles import COMMERCIAL

    scope = Scope.SYNTHETIC
    existing = ResearchBatch.objects.filter(scope=scope, key=key).first()
    if existing:
        return existing
    user, created = get_user_model().objects.get_or_create(
        username="p41-synthetic-fixture", defaults={"is_staff": True}
    )
    if created:
        from django.contrib.auth.models import Permission

        user.set_unusable_password()
        user.save(update_fields=["password"])
        user.user_permissions.set(
            Permission.objects.filter(
                content_type__app_label__in=("crm", "governance", "finance", "memory"),
                codename__in=(
                    "operate_research",
                    "import_history",
                    "simulate_demo",
                    "verify_memory",
                ),
            )
        )
    pointer = ActivePolicy.objects.filter(scope=scope, synthetic=True).first()
    current = (
        pointer.policy
        if pointer
        else policy.activate(
            user,
            policy.draft(
                user,
                scope,
                True,
                1,
                {
                    "standing": list(mandates.OPERATIONS.values()),
                    "allow": [],
                    "deny": ["commercial_email.send"],
                    "require_approval": [],
                    "max_action_usd": "0.50",
                },
            ),
        )
    )
    account = BudgetAccount.objects.filter(scope=scope, synthetic=True).first()
    if not account:
        account = authorize(
            user, scope, True, EXAMPLES, expires_at=timezone.now() + timedelta(days=31)
        )
    prior = account.mandates.order_by("-version").first()
    if prior and mandates.state(prior, timezone.now()) == "active":
        mandate = prior
    else:
        roles = [
            role
            for (role_scope, _phase), role in COMMERCIAL.items()
            if role_scope == scope
        ]
        terms = mandates.pilot_terms().model_copy(
            update={
                "workflows": [r.key for r in roles],
                "roles": {r.key: [r.version] for r in roles},
                "classifications": ["synthetic"],
                "counts_per_minute": 240,
            }
        )
        mandate = mandates.activate(
            user,
            account,
            current,
            terms,
            effective_at=timezone.now(),
            expires_at=min(account.expires_at, timezone.now() + timedelta(days=30)),
            replaces=prior.pk if prior else None,
        )
    batch = schedule(
        user,
        scope,
        {
            "key": key,
            "objective": "Find evidence-backed LTL brokerage prospects",
            "market": "US small freight brokers and 3PLs",
        },
        "fixture",
        "fixture:p41-v1",
        fixture.FixtureDiscovery(),
        mandate=mandate,
    )
    ingest_history(
        user,
        scope,
        "fixture:p41-outreach-v1",
        [
            {
                "company": fixture.company("iris"),
                "domain": "iris.raos.invalid",
                "address": fixture.address("iris"),
                "medium": "email",
            },
            {
                "company": fixture.company("juniper"),
                "domain": "juniper.raos.invalid",
                "address": fixture.address("juniper"),
                "medium": "email",
                "opt_out": True,
            },
        ],
    )
    commercial_memory.remember(
        user,
        scope,
        {
            "kind": "hypothesis",
            "reference": batch.pk,
            "text": "The synthetic broker segment may fit evidence-backed rebill review.",
        },
    )
    return batch
