"""Validate multiple independently accounted SDK tasks through the Compose Celery worker."""

import json
import time
from uuid import uuid4

from compose_smoke import compose


def main():
    key = "p31-" + uuid4().hex

    def demo(op):
        return compose(
            "exec", "-T", "app", "python", "manage.py", "demo_p31", op, "--key", key
        ).stdout.strip()

    demo("start")
    end = time.monotonic() + 90
    while time.monotonic() < end:
        state = json.loads(demo("status"))
        if state["tasks"] == ["succeeded", "succeeded"]:
            break
        assert all(
            s in {"queued", "retry_wait", "running", "succeeded"}
            for s in state["tasks"]
        ), state
        time.sleep(1)
    result = json.loads(demo("exercise"))
    assert len(result["mandates"]) == 1 and result["tasks"] == [
        "succeeded",
        "succeeded",
    ], result
    assert result["counted"] == result["decisions"] == result["settled"] == 4, result
    assert (
        result["individual_proposals"]
        == result["real_counts"]
        == result["real_provider_requests"]
        == 0
    ), result
    assert result["uncertain_holds"] == 1 and set(result["denials"]) == {
        "model",
        "task_limit",
        "classification",
        "expiration",
        "revocation",
    }, result
    print(json.dumps(result, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
