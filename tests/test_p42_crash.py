"""SIGKILL an isolated worker at each PostgreSQL/provider commit boundary."""

import os
import select
import signal
import subprocess
import sys
from datetime import timedelta

from django.db import connection

from apps.communications import outbound
from apps.communications.models import MockProviderReceipt, OutboundExecution
from apps.core.controls import Denied
from tests.test_p42 import MONDAY, MailCase

CHILD = """
import os,signal
from datetime import datetime
from unittest.mock import patch
from apps.communications import outbound
from apps.communications.gmail import MockGmailMailbox
from apps.communications.models import OutboundExecution
e=OutboundExecution.objects.get(pk=os.environ["P42_TEST_EXECUTION"])
provider=MockGmailMailbox(e.mailbox)
stage=os.environ["P42_TEST_STAGE"]
with patch("django.utils.timezone.now",return_value=datetime.fromisoformat(os.environ["P42_TEST_CLOCK"])):
    token=outbound.reserve(e)
    if stage in {"started","received"}:
        wire=outbound.begin(e,token,provider)
    if stage=="received":
        provider.send(wire)
    os.write(int(os.environ["P42_TEST_PIPE"]),b"ready")
    signal.pause()
"""


class MailWorkerTerminationTests(MailCase):
    def kill(self, stage):
        e = self.execution()
        read, write = os.pipe()
        try:
            worker = subprocess.Popen(
                [sys.executable, "manage.py", "shell", "-c", CHILD],
                pass_fds=(write,),
                stdout=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "PGDATABASE": connection.settings_dict["NAME"],
                    "P42_TEST_EXECUTION": str(e.pk),
                    "P42_TEST_STAGE": stage,
                    "P42_TEST_CLOCK": MONDAY.isoformat(),
                    "P42_TEST_PIPE": str(write),
                },
            )
            try:
                self.assertTrue(
                    select.select([read], [], [], 25)[0],
                    "worker failed to reach " + stage,
                )
                self.assertEqual(os.read(read, 5), b"ready")
            finally:
                worker.kill()
                worker.wait(timeout=10)
            self.assertEqual(worker.returncode, -signal.SIGKILL)
        finally:
            os.close(read)
            os.close(write)
        OutboundExecution.objects.filter(pk=e.pk).update(
            reserved_at=MONDAY - timedelta(minutes=3)
        )
        outbound.recover()
        e.refresh_from_db()
        return e

    def test_kill_before_dispatch_recovers_approval(self):
        e = self.kill("reserved")
        self.assertEqual(e.state, "approved")
        self.assertEqual(
            outbound.dispatch(self.owner, e, self.api).state, "provider_accepted"
        )
        self.assertEqual(MockProviderReceipt.objects.count(), 1)

    def test_kill_after_marker_preserves_uncertainty_on_empty_sent_search(self):
        e = self.kill("started")
        self.assertEqual(e.state, "uncertain")
        self.assertEqual(
            outbound.reconcile_send(self.owner, e, self.api).state, "uncertain"
        )
        with self.assertRaises(Denied):
            outbound.dispatch(self.owner, e, self.api)
        self.assertEqual(MockProviderReceipt.objects.count(), 0)

    def test_kill_before_local_receipt_recovers_unique_provider_acceptance(self):
        e = self.kill("received")
        self.assertEqual(e.state, "uncertain")
        self.assertEqual(
            outbound.reconcile_send(self.owner, e, self.api).state, "provider_accepted"
        )
        with self.assertRaises(Denied):
            outbound.dispatch(self.owner, e, self.api)
        self.assertEqual(MockProviderReceipt.objects.count(), 1)
