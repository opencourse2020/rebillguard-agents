# Local operations

- Check `/health/live/` for process liveness and `/health/ready/` for independent database and broker checks. Readiness returns 503 on dependency failure.
- Run `docker compose exec app python manage.py demo status --key KEY` to inspect minimized history.
- If Redis is unavailable during publish, the dispatcher returns a nonzero exit with `broker_unavailable`. The outbox retains the event. Restore Redis, wait for the due time and run `demo dispatch` again. Broker backoff caps at 30 seconds.
- If a worker dies, run `demo recover` after its 60-second lease expires. Then run `demo dispatch` after backoff. Attempt one waits one second and attempt two waits two seconds. Attempt three exhausts the limit.
- If a queue is lost after broker acknowledgement, use `demo redeliver --key KEY` on a queued or retrying task, then dispatch. A duplicate message encounters the same locked task. A terminal task keeps its original outcome.
- If the publisher dies after sending, its sending lease expires in 60 seconds. A new dispatch can publish again. At-least-once delivery applies within this local workflow.
- Inspect the read-only task, run, audit and outbox views under local staff admin. Review failed tasks by correlation ID. To run a separate synthetic experiment, choose a fresh idempotency key.
- Run `python3 tests/compose_smoke.py` only on a disposable P1 stack. The script verifies an outage, actual worker retry, denial and full Compose restart using retained volumes.

## Run the P2 coordinator

From the repository root with the Compose stack running:

```sh
docker compose exec app python manage.py demo seed --role executive
docker compose exec app python manage.py demo enqueue --role executive --key team-review --complexity routine --propose-email
docker compose exec app python manage.py demo dispatch
docker compose exec app python manage.py demo status --role executive --key team-review
```

Inspect the three execution IDs, parent IDs, prompt hashes, actual provider, hypothetical routing, usage and final typed finding. The verified fixture produces score 80 and the QA verdict `verified`. The denied proposal appears in audit. A fresh attempt uses four model turns, three local tool calls and zero API requests. A fresh key identifies a new experiment. Reuse the identical flags with the same key to retrieve the original task.

Use `--role executive` with status or redelivery to select the same logical task. Dispatch and stale recovery work across both roles. If an attempt fails, inspect its stable error code. A transient failure can retry through the outbox. Definition, permission, schema and limit failures require reviewing the role, fixture or configuration. The default command still selects the P1 prospect role.

Run `python3 tests/runtime_smoke.py` after the P1 recovery smoke test in a disposable Compose project. It verifies the persisted executive tree, local tool use, denial and zero spend.
