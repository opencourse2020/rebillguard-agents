import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import connections
from django.test import SimpleTestCase, TransactionTestCase
from django.utils import timezone
from pydantic import ValidationError

from apps.agents.registry import Envelope, SyntheticInput, classify
from apps.core.models import AuditEvent, BusinessObjective
from apps.governance.policy import Action, decision
from apps.orchestration.models import AgentTask, State
from apps.orchestration.services import PayloadConflict, claim, enqueue, finish, recover
from apps.orchestration.tasks import execute
from config.settings import enforce_mode
from workflows.demo_prospect_review import seed


class PolicyTests(SimpleTestCase):
    def test_unsafe_configuration(self):
        for name in ("RAOS_MODE", "RAOS_EXTERNAL_ACTIONS", "RAOS_PROVIDER"):
            with (
                self.subTest(name=name),
                patch.dict(os.environ, {name: "unknown"}),
                self.assertRaises(ImproperlyConfigured),
            ):
                enforce_mode()

    def test_no_external_capabilities(self):
        for action in Action:
            self.assertEqual(decision(action), "denied")
        self.assertEqual(decision("unknown"), "denied")

    def test_only_fixture_input(self):
        for data in (
            {"email": "x"},
            {"company": "other"},
            {"transient_failures": 4},
            {"propose_email": "false"},
        ):
            with self.assertRaises(ValidationError):
                SyntheticInput.model_validate(data)

    def test_fake_is_offline_and_deterministic(self):
        task_id = uuid.uuid4()
        data = SyntheticInput(propose_email=True)
        with patch("socket.socket", side_effect=AssertionError("network access")):
            first = classify(task_id, data, 1)
            self.assertEqual(first, classify(task_id, data, 2))
        with self.assertRaises(ValidationError):
            Envelope.model_validate({**first.model_dump(), "authorized": True})


class DurableTests(TransactionTestCase):
    def setUp(self):
        self.agent = seed()
        self.task = enqueue(self.agent, "demo", {})

    def test_seed_and_idempotency(self):
        self.assertEqual(self.agent, seed())
        self.assertIsNone(BusinessObjective.objects.get().period_end)
        self.assertEqual(
            self.task, enqueue(self.agent, "demo", {"propose_email": False})
        )
        with self.assertRaises(PayloadConflict):
            enqueue(self.agent, "demo", {"propose_email": True})
        self.assertEqual(self.task.events.count(), 1)

    def test_concurrent_claim(self):
        barrier = Barrier(2)

        def compete():
            try:
                barrier.wait(timeout=10)
                return claim(self.task.id) is not None
            finally:
                connections.close_all()

        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(compete) for _ in range(2)]
            self.assertEqual(
                sorted(f.result(timeout=20) for f in futures), [False, True]
            )
        self.assertEqual(self.task.runs.count(), 1)

    def test_recover_and_fence(self):
        old = claim(self.task.id)
        AgentTask.objects.filter(pk=old.pk).update(lease_until=timezone.now())
        self.assertFalse(finish(old.pk, old.lease_token, error="transient"))
        self.assertEqual(recover(), 1)
        self.assertIsNone(claim(old.pk))
        AgentTask.objects.filter(pk=old.pk).update(due=timezone.now())
        new = claim(old.pk)
        self.assertFalse(finish(new.pk, old.lease_token, error="transient"))
        self.assertTrue(
            finish(
                new.pk, new.lease_token, output=classify(new.pk, SyntheticInput(), 2)
            )
        )
        self.assertFalse(finish(new.pk, new.lease_token, error="transient"))
        self.assertEqual(new.runs.filter(outcome="succeeded").count(), 1)

    def test_bounded_retries(self):
        task = enqueue(self.agent, "retry", {"transient_failures": 3})
        for _ in range(3):
            AgentTask.objects.filter(pk=task.pk).update(due=timezone.now())
            execute.run(str(task.id))
        task.refresh_from_db()
        self.assertEqual((task.attempts, task.state), (3, State.FAILED))
        self.assertIsNone(claim(task.pk))
        self.assertEqual(task.events.count(), 3)

    def test_duplicate_delivery_and_denial(self):
        task = enqueue(self.agent, "proposal", {"propose_email": True})
        for _ in range(2):
            execute.run(str(task.pk))
        self.assertEqual(task.runs.count(), 1)
        self.assertEqual(
            task.runs.get().result["result"]["classification"], "ltl_review"
        )
        self.assertEqual(
            AuditEvent.objects.get(
                object_id=task.id, operation="action_denied"
            ).metadata,
            {"action": "commercial_email.send"},
        )

    def test_safe_exception(self):
        with (
            patch(
                "apps.orchestration.tasks.classify",
                side_effect=RuntimeError("private-marker"),
            ),
            self.assertNoLogs(level="WARNING"),
        ):
            execute.run(str(self.task.pk))
        self.assertEqual(self.task.runs.get().error_code, "handler_failure")
        self.assertNotIn("private-marker", str(list(AuditEvent.objects.values())))

    def test_disabled_agent(self):
        self.agent.enabled = False
        self.agent.save()
        self.assertIsNone(claim(self.task.id))
        self.task.refresh_from_db()
        self.assertEqual(self.task.state, State.BLOCKED)

    def test_read_only_admin(self):
        url = f"/admin/orchestration/agenttask/{self.task.pk}/change/"
        self.assertEqual(self.client.get(url).status_code, 302)
        user = get_user_model().objects.create_superuser("reviewer")
        self.client.force_login(user)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Example Freight Test Co.")
        self.assertNotContains(response, "lease_token")
        self.assertEqual(self.client.post(url, {"state": "succeeded"}).status_code, 403)
        self.task.refresh_from_db()
        self.assertEqual(self.task.state, State.QUEUED)
