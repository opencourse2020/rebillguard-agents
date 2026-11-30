"""Exercise the Gmail SDK mock and all five commercial roles through a real Celery worker."""

import json
import time
from uuid import uuid4

from compose_smoke import compose


def command(operation, key):
    return compose(
        "exec", "-T", "app", "python", "manage.py", "demo_p42", operation, "--key", key
    ).stdout.strip()


def wait_jobs(key, count):
    end = time.monotonic() + 150
    while time.monotonic() < end:
        data = json.loads(command("status", key))
        states = [s for _, s in data["jobs"]]
        assert not ({"failed", "blocked"} & set(states)), states
        if len(states) == count and set(states) == {"succeeded"}:
            return data
        time.sleep(1)
    raise TimeoutError("communication workers did not finish")


def main():
    key = "p42-" + uuid4().hex
    ident = command("start", key)
    assert ident == command("start", key)
    wait_jobs(key, 4)
    command("queue-qa", key)
    wait_jobs(key, 6)
    report = json.loads(command("exercise", key))
    assert report["conversations"] >= 12 and report["historical_records"] >= 12
    assert set(report["classifications"]) >= {
        "pricing_question",
        "request_for_information",
        "opt_out",
        "ambiguous_opt_out",
        "ambiguous",
        "hard_bounce",
        "soft_bounce",
        "out_of_office",
        "objection",
        "positive_interest",
    }
    assert report["mock_receipts"] == report["metrics"]["provider_accepted"] == 3
    assert report["uncertain_events"] == report["cancelled_followups"] == 1
    assert (
        report["real_model_requests"]
        == report["real_mailbox_calls"]
        == report["actual_emails_sent"]
        == 0
    )
    assert report["actual_spend_usd"] == "0.00" and report["mock_model_requests"] > 0
    compose("down")
    compose("up", "-d", "--wait")
    after = json.loads(command("status", key))
    assert after == report, (after, report)
    print(json.dumps(after, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
