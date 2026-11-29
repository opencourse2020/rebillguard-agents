"""Run in a disposable Compose project. Drop only this fixture's Redis notification."""

import json
import time
import uuid

from compose_smoke import compose


def command(*args):
    return compose("exec", "-T", "app", "python", "manage.py", *args).stdout.strip()


def status(key):
    return json.loads(command("demo_p3", "status", "--key", key))


def wait_for(fn, timeout=100):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(1)
    raise TimeoutError(fn)


def completed(key):
    state = status(key)
    if state["state"] in {"blocked", "failed"}:
        raise AssertionError(state)
    return state if state["state"] == "succeeded" else None


def main():
    key = "p3-" + uuid.uuid4().hex
    compose("stop", "redis")
    try:
        command("demo_p3", "start", "--key", key)
        wait_for(
            lambda: (
                "True"
                in command(
                    "shell",
                    "-c",
                    f"from apps.orchestration.models import OutboxEvent; print(OutboxEvent.objects.filter(task__key='{key}',error_code='broker_unavailable',state='pending').exists())",
                )
            )
        )
        assert status(key)["state"] == "queued"
        print(
            "Redis stopped; watchdog recorded broker_unavailable and retained the queued task.",
            flush=True,
        )
    finally:
        compose("up", "-d", "--wait", "redis")
    wait_for(lambda: completed(key))
    result = json.loads(command("demo_p3", "exercise", "--key", key))
    assert (
        result["settled_requests"] == 7
        and result["invocations"] == 3
        and result["uncertain_holds"] == 1
    )
    assert result["overspend_denied"] and result["real_requests"] == 0
    assert ["commercial_email.send", "denied"] in result["decisions"]
    assert ["synthetic.record", "consumed"] in result["decisions"] and [
        "synthetic.record",
        "rejected",
    ] in result["decisions"]
    print(json.dumps(result, sort_keys=True), flush=True)
    lost_key = key + "-lost"
    compose("stop", "worker")
    try:
        task_id = command("demo_p3", "start", "--key", lost_key)
        # Select only the message carrying our known UUID on the default Celery queue.
        script = f"""
import base64,json
from redis import Redis
from django.conf import settings
r=Redis.from_url(settings.CELERY_BROKER_URL)
found=0
for item in r.lrange('celery',0,-1):
    msg=json.loads(item)
    args=json.loads(base64.b64decode(msg['body']))[0]
    if args==['{task_id}']:
        found=r.lrem('celery',1,item)
        break
print(found)
"""
        wait_for(lambda: command("shell", "-c", script).splitlines()[-1] == "1")
        compose("restart", "watchdog")
    finally:
        compose("up", "-d", "--wait", "worker")
    wait_for(lambda: completed(lost_key))
    generations = command(
        "shell",
        "-c",
        f"from apps.orchestration.models import AgentTask; print(AgentTask.objects.get(pk='{task_id}').recovery_generation)",
    )
    assert int(generations.splitlines()[-1]) >= 1
    print(
        "Lost fixture notification republished automatically after watchdog restart.",
        flush=True,
    )
    compose("down")
    compose("up", "-d", "--wait")
    assert status(key) == result
    assert completed(lost_key)
    indicators = json.loads(command("watchdog", "--dry-run"))
    assert (
        indicators["dispatcher"]
        and indicators["reconciler"]
        and indicators["uncertain_charges"] >= 1
    )
    print(
        "Full Compose recreation preserved decisions, settled costs, uncertain hold, recovered tasks and healthy heartbeats.",
        flush=True,
    )


if __name__ == "__main__":
    main()
