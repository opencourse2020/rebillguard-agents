import os
import select
import signal
import subprocess
import sys
from datetime import timedelta

from django.db import connection
from django.utils import timezone

from apps.finance.models import ProviderRequest
from apps.orchestration.watchdog import reconcile
from tests.test_p31_standing import StandingCase

CHILD = """
import os,signal
from apps.finance import services as finance
from apps.finance.models import StandingMandate
from apps.agents.models import AgentDefinition
from workflows import p31_demo as demo
m=StandingMandate.objects.get(pk=os.environ['RAOS_TEST_MANDATE'])
agent=AgentDefinition.objects.get(pk=os.environ['RAOS_TEST_ROLE'])
b=demo.claimed(m,agent,'counted-crash')
i,w=demo.sample(b)
evidence=demo.counted(b,i,w)
receipt=finance.reserve(b,i,w,evidence_id=evidence)
finance.mark_dispatch(b,i,w,receipt,evidence_id=evidence)
os.write(int(os.environ['RAOS_TEST_READY']),str(receipt.request_id).encode())
signal.pause()
"""


class StandingCrashTests(StandingCase):
    def test_loss_after_committed_standing_dispatch_preserves_hold_and_decision(self):
        mandate = self.mandate()
        read_fd, write_fd = os.pipe()
        try:
            worker = subprocess.Popen(
                [sys.executable, "manage.py", "shell", "-c", CHILD],
                pass_fds=(write_fd,),
                stdout=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "PGDATABASE": connection.settings_dict["NAME"],
                    "RAOS_TEST_MANDATE": str(mandate.pk),
                    "RAOS_TEST_ROLE": str(self.definition.pk),
                    "RAOS_TEST_READY": str(write_fd),
                },
            )
            try:
                self.assertTrue(select.select([read_fd], [], [], 15)[0])
                pk = os.read(read_fd, 36).decode()
                r = ProviderRequest.objects.get(pk=pk)
                self.assertEqual(r.state, "dispatched")
            finally:
                worker.kill()
                worker.wait(timeout=5)
            self.assertEqual(worker.returncode, -signal.SIGKILL)
        finally:
            os.close(read_fd)
            os.close(write_fd)
        ProviderRequest.objects.filter(pk=pk).update(
            dispatched_at=timezone.now() - timedelta(minutes=5)
        )
        self.assertEqual(reconcile()[1], 1)
        r.refresh_from_db()
        self.assertEqual(r.state, "uncertain")
        self.assertEqual(r.standing_decision.maximum, r.reserved)
        self.assertGreater(r.standing_decision.evidence.input_tokens, 0)
