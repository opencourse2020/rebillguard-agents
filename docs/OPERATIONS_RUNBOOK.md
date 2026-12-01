# Local operations

- Check `/health/live/` for process liveness. `/health/ready/` returns database and broker connectivity and both scheduler heartbeats. A failed component returns 503. Staff can see overdue tasks, repeated failures, pending approvals, uncertain holds and the switch at `/ops/status/`.
- The watchdog performs dispatch and recovery automatically. The manual commands below are available for incident diagnosis.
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

## Run the P3 governed executive

Use a fresh key in a disposable stack. The continuous service delivers the task.

```sh
docker compose exec -T app python manage.py demo_p3 start --key p3-review
docker compose exec -T app python manage.py demo_p3 status --key p3-review
docker compose exec -T app python manage.py demo_p3 exercise --key p3-review
docker compose exec -T app python manage.py watchdog --dry-run
```

Wait for the executive to succeed before running `exercise`. The synthetic operator creates a consumed internal record, a rejected record and a separate interrupted request. Inspect the retained hold, overspend denial, three execution roles and seven settled estimates. The synthetic fixture principal has an unusable password and simulation-only authority.

Run `python3 tests/p3_smoke.py` after both earlier smoke scripts. It stops Redis, observes the retained outbox, removes a single UUID-matched synthetic notification while the worker is stopped, restarts the watchdog, and recreates the Compose stack with retained volumes. Check the per-request ledger before any human resolution of an uncertain charge. [Recovery guidance](RECOVERY_AND_RECONCILIATION.md)

## Communication pilot and inbox

Use Django Admin → Communications for mailbox status, approved participants, consent evidence, classifications, message history, campaigns, QA, execution state and follow-ups. Mailbox detail includes links to aggregate metrics and the CRM dry-run preview. Successful history import requires an unchanged preview digest. Activate an eligible campaign explicitly, inspect the complete draft, run independent QA, and have a separate authorized reviewer approve the exact payload. The release action performs a fresh policy and suppression check.

If synchronization is stale or credentials are revoked, pause communications and investigate the authorized mailbox identity, label, consent and durable cursor. Re-run authorized synchronization after the condition clears. For an uncertain transmission use **Reconcile uncertain transmission against Sent**. A failed or empty match keeps the hold. A hard bounce or opt-out suppresses the exact address across campaigns.

To stop external actions, a staff member with `governance.operate_switch` selects the global entry in Governance → Safety switches and chooses **Stop governed external actions immediately**. Resume only after reviewing outstanding transmissions and permissions. Existing uncertain sends require independent reconciliation.

For the offline acceptance run, use a fresh disposable Compose database. Run `python3 tests/p42_smoke.py` after the five earlier smoke scripts. It recreates the services while keeping PostgreSQL and Redis volumes, then compares the durable demonstration report. [Campaign workflow](CAMPAIGN_WORKFLOW.md) · [Outbound reconciliation](OUTBOUND_RECONCILIATION.md)

## Single-task inference pilot

Use `ops/p43a health` for container identity and worker health, followed by the owner preflight before enqueue. Inspect dispatch markers, count evidence, usage and open exposure with the mandate-specific report. A lost response requires retained financial exposure and external reconciliation. Use the emergency stop and revoke the mandate on unexpected behavior. [Exact commands and shutdown](P43A_SMOKE_TEST_RUNBOOK.md)

Before Gmail live dispatch or Sent reconciliation, move provider I/O outside the outbound and reconciliation database transactions. Verify the reservation, network handoff, uncertainty and receipt boundaries under concurrent updates and worker loss. Before admitting new inbound inquiries, design and review a scoped intake path for previously unknown participants. The present sync filter requires an approved participant and may exclude a legitimate first inquiry. These are prerequisites for the corresponding Gmail milestones.
