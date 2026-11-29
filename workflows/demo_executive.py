from django.db import transaction

from apps.agents.models import AgentDefinition
from apps.agents.roles import CURRENT, EXECUTIVE, resolve


@transaction.atomic
def seed_executive():
    definitions = {}
    for role in CURRENT.values():
        row, _ = AgentDefinition.objects.get_or_create(
            role=role.key,
            prompt_version=role.prompt.version,
            defaults=role.db_defaults(),
        )
        resolve(row)
        definitions[role.key] = row
    return definitions[EXECUTIVE]
