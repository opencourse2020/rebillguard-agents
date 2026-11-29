from django.db import transaction

from apps.agents.models import AgentDefinition
from apps.core.models import BusinessObjective

ROLE = "demo_prospect_review"


@transaction.atomic
def seed():
    BusinessObjective.objects.get_or_create(
        key="original-target",
        defaults={"target_amount": "12000.00", "capital_cap": "1000.00"},
    )
    agent, _ = AgentDefinition.objects.get_or_create(
        role=ROLE, prompt_version="p1-v1", defaults={"limits": {"max_attempts": 3}}
    )
    return agent
