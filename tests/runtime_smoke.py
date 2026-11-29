"""Verify the P2 execution tree through a real worker in the running Compose project."""

import json
import time
import uuid

from compose_smoke import demo


def main():
    key = "p2-" + uuid.uuid4().hex
    flags = ["--role", "executive", "--key", key, "--complexity", "routine"]
    identity = demo("enqueue", *flags, "--propose-email").stdout.strip()
    assert demo("enqueue", *flags, "--propose-email").stdout.strip() == identity
    demo("dispatch")
    until = time.monotonic() + 60
    while time.monotonic() < until:
        status = json.loads(demo("status", *flags).stdout)
        if status["state"] not in ("queued", "running"):
            break
        time.sleep(0.5)
    assert status["id"] == identity and status["state"] == "succeeded", status
    runs = status["executions"]
    assert len(runs) == 3 and all(
        r["provider"] == "fake" and r["execution_status"] == "ok" for r in runs
    )
    root, prospect, quality = runs
    assert [r["routing"]["alias"] for r in runs] == ["default", "routine", "default"]
    assert root["role"] == "demo_executive" and root["parent_id"] is None
    assert [prospect["role"], quality["role"]] == [
        "demo_prospect_review",
        "demo_quality_review",
    ]
    assert all(r["parent_id"] == root["id"] for r in runs[1:])
    assert all(r["model"] == "fake-local" and len(r["prompt_hash"]) == 64 for r in runs)
    assert root["result"]["result"] == {
        "classification": "ltl_review",
        "score": 80,
        "verdict": "verified",
    }
    assert status["audit"].count("action_denied") == 1
    assert (
        status["attempt_usage"]["turns"] == 4 and status["attempt_usage"]["tools"] == 3
    )
    assert (
        status["attempt_usage"]["requests"] == 0
        and status["actual_api_spend_usd"] == "0.00"
    )
    print(
        json.dumps(
            {
                "task": identity,
                "correlation_id": status["correlation_id"],
                "state": status["state"],
                "roles": [r["role"] for r in runs],
                "aliases": [r["routing"]["alias"] for r in runs],
                "result": root["result"]["result"],
                "usage": status["attempt_usage"],
                "spend_usd": status["actual_api_spend_usd"],
                "denials": status["audit"].count("action_denied"),
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
