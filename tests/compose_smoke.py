"""Run explicitly in a disposable, running P1 Compose project. Stops its Redis service."""

import json
import subprocess
import time
import uuid


def compose(*args, check=True):
    return subprocess.run(
        ["docker", "compose", *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=120,
    )


def demo(operation, *args, check=True):
    return compose(
        "exec",
        "-T",
        "app",
        "python",
        "manage.py",
        "demo",
        operation,
        *args,
        check=check,
    )


def wait_success(key):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        demo("dispatch")
        state = json.loads(demo("status", "--key", key).stdout)
        if state["state"] == "succeeded" and all(
            event == "sent" for event in state["outbox"]
        ):
            return state
        assert state["state"] != "failed", state
        time.sleep(1)
    raise TimeoutError(key)


def main():
    # The P1 manual-publisher outage check owns dispatch until its full-stack restart.
    compose("stop", "watchdog")
    key = "smoke-" + uuid.uuid4().hex
    args = ["--key", key, "--transient-failures", "1", "--propose-email"]
    identity = demo("enqueue", *args).stdout.strip()
    assert demo("enqueue", *args).stdout.strip() == identity
    conflict = demo("enqueue", "--key", key, check=False)
    assert conflict.returncode and "idempotency_conflict" in conflict.stderr
    compose("stop", "redis")
    try:
        outage = demo("dispatch", check=False)
        assert outage.returncode and "broker_unavailable" in outage.stderr, outage
        pending = json.loads(demo("status", "--key", key).stdout)
        assert pending["state"] == "queued" and pending["outbox"] == ["pending"], (
            pending
        )
        print("broker stopped: broker_unavailable, pending outbox", flush=True)
    finally:
        compose("up", "-d", "--wait", "redis")
    # Exercise at-least-once delivery while a retry is also due.
    demo("redeliver", "--key", key)
    result = wait_success(key)
    assert result["id"] == identity and result["attempts"] == 2
    assert [run["outcome"] for run in result["runs"]] == ["failed", "succeeded"]
    assert result["runs"][0]["error_code"] == "transient"
    assert (
        result["outbox"] == ["sent", "sent", "sent"]
        and "action_denied" in result["audit"]
    )
    print(json.dumps(result), flush=True)
    compose("down")
    compose("up", "-d", "--wait")
    restored = json.loads(demo("status", "--key", key).stdout)
    assert restored == result
    print("full Compose recreation: task, runs, audit and outbox matched", flush=True)


if __name__ == "__main__":
    main()
