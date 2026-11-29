"""Kill separate Python worker processes only after their PostgreSQL commits become visible."""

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
from tests.test_p3_memory_policy import P3Case

WORKER = """
import os,signal
from apps.finance import services as f
from apps.orchestration.services import claim
from workflows.p3_demo import binding,fixture_request,start
task=claim(start(os.environ["RAOS_CRASH_KEY"]).pk)
b=binding(task)
i,w=fixture_request(b)
r=f.reserve(b,i,w)
point=os.environ["RAOS_CRASH_POINT"]
if point!="reserved": f.mark_dispatch(b,i,w,r)
if point=="received": f.receive(r,"resp_crash")
os.write(int(os.environ["RAOS_READY_FD"]),str(r.request_id).encode())
signal.pause()
"""


class CrashTests(P3Case):
    def test_process_death_on_either_side_of_dispatch_and_after_receipt(self):
        for point, expected in (
            ("reserved", "released"),
            ("dispatched", "uncertain"),
            ("received", "uncertain"),
        ):
            with self.subTest(point=point):
                read_fd, write_fd = os.pipe()
                try:
                    proc = subprocess.Popen(
                        [sys.executable, "manage.py", "shell", "-c", WORKER],
                        pass_fds=(write_fd,),
                        stdout=subprocess.DEVNULL,
                        env={
                            **os.environ,
                            "PGDATABASE": connection.settings_dict["NAME"],
                            "RAOS_CRASH_KEY": "crash-" + point,
                            "RAOS_CRASH_POINT": point,
                            "RAOS_READY_FD": str(write_fd),
                        },
                    )
                    try:
                        self.assertTrue(
                            select.select([read_fd], [], [], 12)[0],
                            "worker missed checkpoint",
                        )
                        pk = os.read(read_fd, 36).decode()
                        self.assertEqual(
                            ProviderRequest.objects.get(pk=pk).state, point
                        )
                    finally:
                        proc.kill()
                        proc.wait(timeout=5)
                    self.assertEqual(proc.returncode, -signal.SIGKILL)
                finally:
                    os.close(read_fd)
                    os.close(write_fd)
                old = timezone.now() - timedelta(minutes=5)
                updates = {"created_at": old}
                if point != "reserved":
                    updates["dispatched_at"] = old
                if point == "received":
                    updates["received_at"] = old
                ProviderRequest.objects.filter(pk=pk).update(**updates)
                self.assertEqual(reconcile()[1], 1)
                self.assertEqual(ProviderRequest.objects.get(pk=pk).state, expected)
