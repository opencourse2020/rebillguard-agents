from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import override_settings
from django.utils import timezone

from apps.agents.roles import SCOPE
from apps.finance.models import ProviderRequest
from apps.memory import services as memory
from apps.orchestration.dispatcher import dispatch
from apps.orchestration.models import AgentTask, OutboxEvent, ServicePulse, State
from apps.orchestration.services import claim, finish
from apps.orchestration.tasks import execute
from apps.orchestration.watchdog import inspect, pulse, reconcile
from tests.test_p3_memory_policy import P3Case, race
from workflows.p3_demo import exercise


@override_settings(RAOS_RECOVERY_GRACE=2)
class RecoveryTests(P3Case):
    def test_concurrent_republication_and_generation_cap(self):
        old = timezone.now() - timedelta(seconds=60)
        for expected in range(1, 4):
            AgentTask.objects.update(due=old)
            OutboxEvent.objects.update(state="sent", sent_at=old)
            race(lambda _: reconcile(), range(3))
            self.task.refresh_from_db()
            self.assertEqual(self.task.recovery_generation, expected)
            self.assertEqual(self.task.events.filter(state="pending").count(), 1)
            self.assertEqual(self.task.events.count(), expected + 1)
            self.assertEqual(reconcile(), (0, 0))
        AgentTask.objects.update(due=old)
        OutboxEvent.objects.update(state="sent", sent_at=old)
        self.assertEqual(reconcile(), (1, 0))
        self.task.refresh_from_db()
        self.assertEqual(self.task.state, State.FAILED)

    def test_expired_publisher_deadline_and_dry_inspection(self):
        old = timezone.now() - timedelta(seconds=1)
        OutboxEvent.objects.update(
            state="sending", due=old, lease_token=uuid4(), lease_until=old
        )
        self.assertEqual(inspect()["abandoned_publishers"], 1)
        with patch("apps.orchestration.dispatcher.execute.apply_async") as publish:
            self.assertEqual(dispatch(limit=1), (1, True))
            publish.assert_called_once()
        task = claim(self.task.pk)
        AgentTask.objects.update(deadline=old)
        self.assertEqual(inspect()["overdue_tasks"], 1)
        self.assertEqual(self.task.runs.get().outcome, "running")
        self.assertEqual(reconcile(), (1, 0))
        self.assertEqual(self.task.runs.get().error_code, "timeout")
        self.assertFalse(finish(task.pk, task.lease_token, error="handler_failure"))
        pulse("dispatcher")
        pulse("reconciler")
        self.assertTrue(inspect()["reconciler"])
        ServicePulse.objects.update(last_success=old - timedelta(seconds=60))
        self.assertFalse(inspect()["dispatcher"])

    def test_governed_sdk_worker_and_settlement_tree(self):
        with patch(
            "socket.socket.connect", side_effect=AssertionError("external network")
        ):
            execute.run(self.task.pk)
        self.task.refresh_from_db()
        self.assertEqual(
            self.task.state, State.SUCCEEDED, self.task.runs.get(parent=None).error_code
        )
        result = exercise(self.task.key)
        self.assertEqual(result["settled_requests"], 7)
        self.assertEqual(result["real_requests"], 0)
        self.assertEqual(result["uncertain_holds"], 1)
        self.assertTrue(result["overspend_denied"])
        self.assertEqual(result["invocations"], 3)
        self.assertIn(("commercial_email.send", "denied"), result["decisions"])
        self.assertIn(("synthetic.record", "consumed"), result["decisions"])
        self.assertIn(("synthetic.record", "rejected"), result["decisions"])
        self.assertEqual(result, exercise(self.task.key))
        self.assertTrue(memory.retrieve(SCOPE, {}, verified=True).records)
        for r in ProviderRequest.objects.filter(task=self.task):
            self.assertEqual(r.entries.count(), 5)
            self.assertLessEqual(r.created_at, r.dispatched_at)
            self.assertLessEqual(r.dispatched_at, r.received_at)
            self.assertLessEqual(r.received_at, r.observed_at)
            self.assertLessEqual(r.observed_at, r.settled_at)
            self.assertEqual(r.invocation, self.task.runs.get(pk=r.invocation).pk)
