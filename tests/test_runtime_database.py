import asyncio
import hashlib
import json
import time
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase
from django.utils import timezone

from apps.agents.limits import Fault
from apps.agents.models import AgentDefinition
from apps.agents.registry import SyntheticInput
from apps.agents.roles import CURRENT, EXEC, LEGACY, QA, REVIEW, SCOPE, resolve
from apps.agents.runtime import Runtime
from apps.core.models import AuditEvent
from apps.orchestration.models import AgentTask, State
from apps.orchestration.services import claim, enqueue, finish, recover
from apps.orchestration.tasks import execute
from workflows.demo_executive import seed_executive


class DurableRuntimeTests(TransactionTestCase):
    def setUp(self):
        self.agent = seed_executive()
        self.task = enqueue(self.agent, "coordination", {"propose_email": True})

    def test_version_pins_and_denials(self):
        for field, value in (
            ("prompt_version", "unknown"),
            ("role", "arbitrary.module"),
            ("definition_version", 2),
            ("model_alias", "escalation"),
            ("tool_allowlist", ["http"]),
            ("limits", {"max_attempts": 99}),
        ):
            with (
                self.subTest(field=field),
                patch.object(self.agent, field, value),
                self.assertRaisesRegex(Fault, "definition_denied"),
            ):
                resolve(self.agent)
        AgentDefinition.objects.filter(pk=self.agent.pk).update(tool_allowlist=["http"])
        self.assertIsNone(claim(self.task.id))
        self.task.refresh_from_db()
        self.assertEqual(self.task.state, State.BLOCKED)
        self.assertFalse(self.task.runs.exists())

    def test_missing_child_registration(self):
        AgentDefinition.objects.filter(role=QA.key).update(enabled=False)
        execute.run(self.task.id)
        self.assertEqual(self.task.runs.get().error_code, "definition_denied")

    def test_persisted_tree_and_duplicate_delivery(self):
        for _ in range(2):
            execute.run(self.task.id)
        self.task.refresh_from_db()
        self.assertEqual(self.task.state, State.SUCCEEDED)
        root = self.task.runs.get(parent=None)
        self.assertEqual(root.execution_status, "ok")
        self.assertEqual(root.children.count(), 2)
        self.assertEqual(self.task.events.count(), 1)
        events = AuditEvent.objects.filter(correlation_id=self.task.correlation_id)
        self.assertEqual(events.filter(operation="action_denied").count(), 1)
        self.assertEqual(events.filter(operation="delegated_run").count(), 2)
        for run in self.task.runs.all():
            self.assertEqual(run.definition_version, CURRENT[run.role].version)
            self.assertEqual(run.prompt_hash, CURRENT[run.role].prompt.digest)
            self.assertLessEqual(run.started_at, run.finished_at)
            self.assertEqual(run.estimated_cost_usd, 0)
            self.assertEqual(run.provider, "fake")
        self.assertEqual(
            root.children.get(role=REVIEW.key).result["result"]["score"], 80
        )

    def test_stale_tree_cannot_write_children_or_audit(self):
        task = claim(self.task.id)
        root_id = task.runs.get().id
        records = asyncio.run(
            Runtime(CURRENT).execute(
                EXEC,
                task.payload,
                task_id=task.id,
                attempt=task.attempts,
                scope=SCOPE,
                correlation_id=task.correlation_id,
                deadline=time.monotonic() + 30,
                root_id=root_id,
            )
        )
        self.assertEqual(len(records), 3)
        AgentTask.objects.filter(pk=task.id).update(lease_until=timezone.now())
        self.assertEqual(recover(), 1)
        AgentTask.objects.filter(pk=task.id).update(due=timezone.now())
        new = claim(task.id)
        self.assertFalse(finish(task.id, task.lease_token, records=records))
        self.assertEqual(task.runs.count(), 2)
        self.assertFalse(AuditEvent.objects.filter(operation="action_denied").exists())
        AgentTask.objects.filter(pk=task.id).update(
            deadline=timezone.now() - timedelta(seconds=1)
        )
        self.assertFalse(finish(task.id, new.lease_token, records=records))
        self.assertEqual(task.runs.get(attempt=2).error_code, "timeout")


class MigrationTests(TransactionTestCase):
    def test_upgrade_keeps_p1_identity_history_and_pending_delivery(self):
        old = [("agents", "0001_initial"), ("orchestration", "0001_initial")]
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        executor.migrate(old)
        try:
            state = executor.loader.project_state(old).apps
            definition = state.get_model("agents", "AgentDefinition").objects.create(
                role=LEGACY.key, prompt_version="p1-v1", limits={"max_attempts": 3}
            )
            payload = SyntheticInput().model_dump(mode="json")
            digest = hashlib.sha256(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest()
            tasks = state.get_model("orchestration", "AgentTask").objects
            fields = dict(
                task_type=LEGACY.key,
                scope=SCOPE,
                digest=digest,
                payload=payload,
                agent=definition,
            )
            prior = tasks.create(**fields, key="done", state="succeeded", attempts=1)
            queued = tasks.create(**fields, key="queued")
            history = state.get_model("orchestration", "AgentRun").objects.create(
                task=prior,
                attempt=1,
                provider="fake",
                model="fake-local",
                outcome="succeeded",
                prompt_version="p1-v1",
                result={"legacy": "retained"},
                usage={"input_tokens": 0, "output_tokens": 0},
            )
            event = state.get_model("orchestration", "OutboxEvent").objects.create(
                task=queued,
                correlation_id=queued.correlation_id,
                due=timezone.now(),
                payload={"task_id": str(queued.pk)},
            )
        finally:
            MigrationExecutor(connection).migrate(latest)
        row = AgentDefinition.objects.get(pk=definition.pk)
        self.assertEqual(resolve(row), LEGACY)
        self.assertEqual(enqueue(row, "done", {}).id, prior.id)
        run = AgentTask.objects.get(pk=prior.pk).runs.get()
        self.assertEqual(
            (run.id, run.result, run.parent_id),
            (history.id, {"legacy": "retained"}, None),
        )
        self.assertEqual(run.prompt_hash, "")
        self.assertIsNone(run.estimated_cost_usd)
        self.assertEqual(enqueue(row, "queued", {}).events.get().id, event.id)
        execute.run(queued.pk)
        self.assertEqual(
            AgentTask.objects.get(pk=queued.pk).runs.get().outcome, "succeeded"
        )


class SDKAccountingTests(TransactionTestCase):
    def test_delegated_costs_persist_once_per_call(self):
        from decimal import Decimal
        from types import SimpleNamespace

        from apps.agents.openai_provider import OpenAIProvider
        from tests.test_openai_provider import output, response, text_item

        task = claim(
            enqueue(seed_executive(), "mock-SDK", {"complexity": "routine"}).pk
        )
        prospect = output(SimpleNamespace(task_id=task.id))
        quality = {
            **prospect,
            "result": {"verdict": "verified"},
            "evidence_refs": ["fixture:qa"],
        }
        summary = {
            **prospect,
            "evidence_refs": ["fixture:ltl", "fixture:qa"],
            "result": {**prospect["result"], **quality["result"]},
        }
        answers = iter([{"children": list(EXEC.delegates)}, prospect, quality, summary])
        requested_models = []

        async def respond(body):
            self.assertFalse(connection.in_atomic_block)
            requested_models.append(body["model"])
            status, raw = response(
                [text_item(next(answers))],
                {
                    "input_tokens": 10,
                    "output_tokens": 6,
                    "total_tokens": 16,
                    "input_tokens_details": {"cached_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 2},
                },
            )
            raw["model"] = body["model"]
            return status, raw

        records = asyncio.run(
            Runtime(CURRENT, OpenAIProvider(respond)).execute(
                EXEC,
                task.payload,
                task_id=task.id,
                attempt=task.attempts,
                scope=task.scope,
                correlation_id=task.correlation_id,
                deadline=time.monotonic() + 20,
                root_id=task.runs.get().id,
            )
        )
        self.assertEqual(records[0].status, "ok")
        self.assertTrue(finish(task.pk, task.lease_token, records=records))
        self.assertEqual(
            requested_models,
            ["gpt-6.2-sol", "gpt-6-luna", "gpt-6.2-sol", "gpt-6.2-sol"],
        )
        self.assertEqual(sum(r.usage["requests"] for r in task.runs.all()), 4)
        self.assertEqual(
            sum(r.estimated_cost_usd for r in task.runs.all()), Decimal("0.000244")
        )
        self.assertEqual(
            set(task.runs.values_list("cost_state", flat=True)), {"estimated"}
        )
