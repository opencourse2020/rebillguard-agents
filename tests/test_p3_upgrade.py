from datetime import date

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.core.models import BusinessObjective
from apps.finance.models import BudgetAccount
from apps.governance.models import SafetySwitch
from apps.orchestration.models import AgentRun, AgentTask


class UpgradeTests(TransactionTestCase):
    def test_p2_ledgerless_history_upgrades_without_creating_authority(self):
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        old = [
            ("core", "0001_initial"),
            ("agents", "0002_agentdefinition_definition_version"),
            ("orchestration", "0002_remove_agentrun_unique_attempt_and_more"),
        ]
        executor.migrate(
            [("finance", None), ("governance", None), ("memory", None), *old]
        )
        try:
            apps = executor.loader.project_state(old).apps
            obj = apps.get_model("core", "BusinessObjective").objects.create(
                key="original-target",
                capital_cap="1000",
                target_amount="12000",
                period_start=date(2025, 5, 1),
            )
            definition = apps.get_model("agents", "AgentDefinition").objects.create(
                role="demo_executive", prompt_version="p2-v1"
            )
            task = apps.get_model("orchestration", "AgentTask").objects.create(
                agent=definition,
                task_type="demo_executive",
                scope="synthetic-demo",
                key="old",
                digest="a" * 64,
                payload={},
                attempts=1,
                state="succeeded",
            )
            runs = apps.get_model("orchestration", "AgentRun").objects
            fields = dict(
                task=task,
                attempt=1,
                provider="openai_mock",
                model="gpt-6.2-sol",
                prompt_version="p2-v1",
                outcome="succeeded",
                cost_state="estimated",
                estimated_cost_usd="0.000244",
                usage={"requests": 1},
            )
            root = runs.create(role="demo_executive", **fields)
            child = runs.create(
                parent=root,
                role="demo_quality_review",
                result={"verdict": "verified"},
                **fields,
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
        current = AgentRun.objects.get(pk=child.pk)
        self.assertEqual(
            (current.parent_id, current.task_id, current.result, current.usage),
            (root.pk, task.pk, {"verdict": "verified"}, {"requests": 1}),
        )
        self.assertEqual(AgentTask.objects.get(pk=task.pk).recovery_generation, 0)
        objective = BusinessObjective.objects.get(pk=obj.pk)
        self.assertEqual(
            (
                objective.period_start,
                objective.period_end,
                objective.capital_remaining,
                objective.collected_revenue,
            ),
            (date(2025, 5, 1), None, None, None),
        )
        self.assertFalse(BudgetAccount.objects.exists())
        self.assertTrue(SafetySwitch.objects.filter(key="global").exists())
