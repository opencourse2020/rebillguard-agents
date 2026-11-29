"""Run the offline commercial workflow through a real Compose Celery worker."""

import json
import time
from uuid import uuid4

from compose_smoke import compose


def command(*args):
    return compose("exec", "-T", "app", "python", "manage.py", *args).stdout.strip()


def main():
    key = "p41-" + uuid4().hex
    compose("stop", "worker")
    try:
        batch = command("demo_p41", "start", "--key", key)
        assert batch == command("demo_p41", "start", "--key", key)
        # Simulate losing the worker after a committed claim. The watchdog recovers the lease.
        script = f"""
from datetime import timedelta
from django.utils import timezone
from apps.orchestration.services import claim
from apps.orchestration.models import AgentTask
from apps.crm.models import ResearchTask
job = ResearchTask.objects.get(batch_id='{batch}', phase='research', prospect__domain='aster.raos.invalid')
task = claim(job.task_id)
assert task
AgentTask.objects.filter(pk=task.pk).update(lease_until=timezone.now()-timedelta(seconds=1))
"""
        command("shell", "-c", script)
    finally:
        compose("up", "-d", "--wait", "worker")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        report = json.loads(command("demo_p41", "status", "--key", key))
        if report["complete"]:
            break
        time.sleep(2)
    expected = {
        "complete": True,
        "imported": 21,
        "duplicates": 1,
        "identity_conflicts": 1,
        "research_completed": 19,
        "priority_a": 5,
        "priority_b": 3,
        "blocked": 11,
        "previously_contacted": 1,
        "suppressed": 1,
        "failed_jobs": 0,
        "mock_counts": 58,
        "mock_settled": 58,
        "missing_evidence": 7,
        "attempts": 2,
        "real_model_requests": 0,
        "real_research_requests": 0,
        "actual_spend_usd": "0.00",
    }
    assert all(report[key] == value for key, value in expected.items()), report
    assert report["scores"]["thistle.raos.invalid"] == {
        "score": 100,
        "state": "outreach_ready",
    }
    assert report["scores"]["kelp.raos.invalid"] == {
        "score": 0,
        "state": "needs_review",
    }
    print(json.dumps(report, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
