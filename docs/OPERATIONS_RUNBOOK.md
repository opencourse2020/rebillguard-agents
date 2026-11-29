# Local operations

- Check `/health/live/` for process liveness and `/health/ready/` for independent database and broker checks. Readiness returns 503 on dependency failure.
- Run `docker compose exec app python manage.py demo status --key KEY` to inspect minimized history.
- If Redis is unavailable during publish, the dispatcher returns a nonzero exit with `broker_unavailable`. The outbox retains the event. Restore Redis, wait for the due time and run `demo dispatch` again. Broker backoff caps at 30 seconds.
- If a worker dies, run `demo recover` after its 60-second lease expires. Then run `demo dispatch` after backoff. Attempt one waits one second and attempt two waits two seconds. Attempt three exhausts the limit.
- If a queue is lost after broker acknowledgement, use `demo redeliver --key KEY` on a queued or retrying task, then dispatch. A duplicate message encounters the same locked task. A terminal task keeps its original outcome.
- If the publisher dies after sending, its sending lease expires in 60 seconds. A new dispatch can publish again. At-least-once delivery applies within this local workflow.
- Inspect the read-only task, run, audit and outbox views under local staff admin. Review failed tasks by correlation ID. To run a separate synthetic experiment, choose a fresh idempotency key.
- Run `python3 tests/compose_smoke.py` only on a disposable P1 stack. The script verifies an outage, actual worker retry, denial and full Compose restart using retained volumes.
