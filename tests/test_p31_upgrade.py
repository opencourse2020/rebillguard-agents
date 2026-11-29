from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.finance.models import ProviderRequest, StandingMandate
from apps.orchestration.services import claim
from workflows.p3_demo import start


class UpgradeTests(TransactionTestCase):
    def test_p3_approval_and_uncertain_commitment_survive_upgrade(self):
        task = claim(start("historical-p3").pk)
        root = task.runs.get()
        grant = task.actionproposal_set.get()
        old = [("finance", "0002_providerrequest_short_context")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            apps = executor.loader.project_state(old).apps
            requests = apps.get_model("finance", "ProviderRequest").objects
            account = apps.get_model("finance", "BudgetAccount").objects.get(
                synthetic=True
            )
            row = requests.create(
                task_id=task.pk,
                account=account,
                root_id=root.pk,
                attempt=1,
                invocation=root.pk,
                sequence=1,
                correlation_id=task.correlation_id,
                proposal_id=grant.pk,
                role=root.role,
                tier="default",
                model="gpt-6.2-sol",
                provider="openai_mock",
                pricing_version="archived",
                rates={"input": "2", "cached": "0.10", "output": "10"},
                body_digest="a" * 64,
                receipt_key_hash="b" * 64,
                max_input=1000,
                max_output=100,
                reserved="0.003",
                state="uncertain",
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
        new = ProviderRequest.objects.get(pk=row.pk)
        self.assertIsNone(new.standing_decision_id)
        self.assertEqual(
            (new.proposal_id, new.root_id, new.state, new.reserved),
            (grant.pk, root.pk, "uncertain", Decimal("0.003")),
        )
        self.assertFalse(StandingMandate.objects.exists())
