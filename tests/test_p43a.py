import os
import tempfile
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx2
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from apps.agents import provider_transport
from apps.agents.limits import Fault
from apps.agents.roles import STANDING
from apps.core.controls import Denied
from apps.finance import counting, mandates, pilot
from apps.finance.models import (
    BudgetAccount,
    CountAttempt,
    MandateTask,
    ProviderRequest,
)
from apps.governance import services as policy
from apps.governance.models import SafetySwitch
from apps.orchestration.tasks import execute
from tests.test_p3_memory_policy import race
from workflows.p3_provider_fixture import respond


@override_settings(
    RAOS_PILOT=True,
    RAOS_STANDING_LIVE=True,
    RAOS_LIVE=False,
    RAOS_COUNT_TARIFF_REVISION=counting.REVIEWED_COUNT_TARIFF.version,
)
class PilotTests(TransactionTestCase):
    """Only disposable test DB authority. Every possible provider boundary is replaced."""

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.now = datetime(2026, 11, 30, 12, tzinfo=UTC)
        self.stack.enter_context(
            patch("django.utils.timezone.now", return_value=self.now)
        )
        self.stack.enter_context(
            patch.dict(
                os.environ,
                {
                    "RAOS_EXTERNAL_ACTIONS": "disabled",
                    "RAOS_BUILD_REVISION": "a" * 40,
                    "RAOS_IMAGE_ID": "sha256:" + "b" * 64,
                },
            )
        )
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.secret = Path(directory) / "synthetic"
        self.secret.write_text("inert-test-placeholder")
        self.secret.chmod(0o600)
        self.stack.enter_context(
            patch.object(provider_transport, "SECRET_PATH", self.secret)
        )
        self.stack.enter_context(
            patch(
                "apps.finance.pilot.heartbeats",
                return_value={"dispatcher": True, "reconciler": True},
            )
        )
        self.worker = self.stack.enter_context(
            patch("apps.finance.pilot.app.control.inspect")
        )
        self.worker.return_value.ping.return_value = {
            "celery@pilot-worker": {"ok": "pong"}
        }
        self.count = self.stack.enter_context(
            patch("apps.agents.token_counter.fixed_post")
        )
        self.inference = self.stack.enter_context(
            patch("apps.agents.governed_provider.fixed_post")
        )
        SafetySwitch.objects.get_or_create(key="global", defaults={"stopped": False})
        self.owner = get_user_model().objects.create_superuser("pilot-test")
        self.facts = dict(
            period_start=self.now.date(),
            period_end=(self.now + timedelta(days=3)).date(),
            expenses="0.00",
            revenue="0.00",
            remaining="1.00",
            capital_cap="1000",
            allocation="0.09",
        )

    def activate(self):
        return pilot.activate(self.owner, **self.facts)

    def test_preflight_and_owner_facts_no_provider_operations(self):
        with self.assertRaises(Denied):
            pilot.review(**{**self.facts, "remaining": "1000.00", "expenses": "100"})
        with self.assertRaises(Denied):
            pilot.review(**{**self.facts, "allocation": "0.26"})
        self.assertFalse(BudgetAccount.objects.filter(synthetic=False).exists())
        m = self.activate()
        self.assertEqual(pilot.preflight(m).role, STANDING.key)
        self.assertLessEqual(m.expires_at, self.now + timedelta(hours=24))
        with self.assertRaises(Denied):
            self.activate()
        with patch("django.utils.timezone.now", return_value=m.expires_at):
            with self.assertRaisesRegex(Denied, "authority"):
                pilot.preflight(m)
        self.worker.return_value.ping.return_value = {}
        with self.assertRaisesRegex(Denied, "worker_unhealthy"):
            pilot.preflight(m)
        self.count.assert_not_called()
        self.inference.assert_not_called()

    def test_configuration_denials(self):
        m = self.activate()
        for override in (
            {"RAOS_PRICING": {}},
            {"RAOS_PRICING": {**settings.RAOS_PRICING, "review_until": "2026-11-29"}},
            {"RAOS_COUNT_TARIFF_REVISION": "unreviewed"},
            {"RAOS_LIVE": True},
            {"GMAIL_READ_ENABLED": True},
            {"GMAIL_SEND_ENABLED": True},
            {"RAOS_COMMERCIAL_LIVE": True},
            {"RAOS_RESEARCH_LIVE": True},
            {"MODEL_ALIASES": {**settings.MODEL_ALIASES, "routine": "gpt-6.2-astra"}},
        ):
            with (
                self.subTest(override=tuple(override)),
                override_settings(**override),
                self.assertRaises((Denied, Fault)),
            ):
                pilot.preflight(m)
        self.secret.chmod(0o644)
        with self.assertRaisesRegex(Denied, "unsafe_secret"):
            pilot.preflight(m)
        self.secret.unlink()
        with self.assertRaisesRegex(Denied, "secret_unavailable"):
            pilot.preflight(m)

    def test_concurrent_single_task_stop_and_budget(self):
        m = self.activate()
        definition = pilot.preflight(m)
        for key, data in (
            ("arbitrary", {}),
            ("smoke-" + str(m.pk), {"complexity": "complex"}),
        ):
            with self.assertRaises(Denied):
                mandates.assign(m, definition, key, data)
        ids = race(lambda _: pilot.enqueue(self.owner, m).pk, range(3))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(MandateTask.objects.filter(mandate=m).count(), 1)
        BudgetAccount.objects.filter(pk=m.account_id).update(routine_task=0)
        with self.assertRaisesRegex(Denied, "budget_exceeded"):
            pilot.preflight(m)
        policy.switch(self.owner, True)
        with self.assertRaisesRegex(Denied, "kill_switch"):
            pilot.preflight(m)

    def due_task(self, mandate):
        task = pilot.enqueue(self.owner, mandate)
        # DateTimeField's default captured the system clock when Django loaded the model.
        task.due = self.now
        task.save(update_fields=["due"])
        return task

    def mock_count(self):
        self.count.return_value = httpx2.Response(
            200, json={"object": "response.input_tokens", "input_tokens": 480}
        )

    def test_mocked_execution_and_redacted_evidence(self):
        m = self.activate()
        task = self.due_task(m)
        self.mock_count()

        async def wire(endpoint, body, key, request_id, timeout):
            self.assertEqual(endpoint, mandates.INFERENCE)
            self.assertEqual(body["max_output_tokens"], 512)
            req = SimpleNamespace(
                output_schema=STANDING.output_schema,
                role=STANDING,
                data=STANDING.input_schema(),
            )
            status, raw = await respond(body, req, SimpleNamespace(task_id=task.pk))
            return httpx2.Response(status, json=raw)

        self.inference.side_effect = wire
        execute.run(task.pk)
        task.refresh_from_db()
        self.assertEqual(task.state, "succeeded")
        self.assertEqual(mandates.state(m, timezone.now()), "revoked")
        self.assertEqual(pilot.enqueue(self.owner, m).pk, task.pk)
        execute.run(task.pk)
        self.assertEqual(self.inference.await_count, 2)
        self.assertEqual(self.count.await_count, 2)
        result = pilot.report(m)
        for value in (
            "validation passed",
            "observed model gpt-6-luna",
            "input_tokens 120",
            "reasoning_tokens 5",
            "pending / unknown",
            "Count dispatch markers 2",
            counting.REVIEWED_COUNT_TARIFF.version,
        ):
            self.assertIn(value, result)
        for value in (
            STANDING.prompt.instructions,
            "inert-test-placeholder",
            "fixture:ltl",
        ):
            self.assertNotIn(value, result)

    def test_lost_response_retains_commitment_and_closes(self):
        m = self.activate()
        task = self.due_task(m)
        self.mock_count()
        self.inference.side_effect = TimeoutError()
        execute.run(task.pk)
        r = ProviderRequest.objects.get(task=task)
        self.assertEqual(r.state, "uncertain")
        self.assertGreater(r.reserved, 0)
        self.assertEqual(mandates.state(m, timezone.now()), "revoked")
        self.assertIn(f"Open financial exposure USD {r.reserved}", pilot.report(m))
        self.assertEqual(pilot.enqueue(self.owner, m).pk, task.pk)
        execute.run(task.pk)
        self.assertEqual(self.inference.await_count, 1)

    def test_wrong_build_revocation_and_request_ceiling(self):
        m = self.activate()
        task = self.due_task(m)
        with patch.dict(os.environ, {"RAOS_BUILD_REVISION": "f" * 40}):
            execute.run(task.pk)
        self.assertEqual(CountAttempt.objects.filter(task=task).count(), 0)
        self.assertEqual(mandates.state(m, timezone.now()), "revoked")
        with self.assertRaises(Denied):
            pilot.preflight(m)
        self.assertEqual(m.terms["requests_per_task"], 2)

    def test_unexpected_response_model_closes_with_exposure(self):
        m = self.activate()
        task = self.due_task(m)
        self.mock_count()
        self.inference.return_value = httpx2.Response(
            200, json={"id": "resp_wrong", "model": "gpt-6.2-sol"}
        )
        execute.run(task.pk)
        report = pilot.report(m)
        self.assertEqual(self.inference.await_count, 1)
        self.assertEqual(ProviderRequest.objects.get(task=task).state, "uncertain")
        self.assertIn("observed model gpt-6.2-sol", report)
        self.assertIn("Mandate " + str(m.pk) + " (revoked)", report)
