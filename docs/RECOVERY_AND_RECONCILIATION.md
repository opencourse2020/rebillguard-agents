# Recovery and reconciliation

Compose starts one `watchdog` service after migrations. It runs recovery, records the reconciler pulse, dispatches eligible outbox entries and records the dispatcher pulse after a successful publish cycle. The default polling interval is two seconds. `--interval` accepts one through ten seconds. Each phase considers at most 50 rows. Database errors release the connection before the next poll. Broker failures return the event to pending with a delay of up to 30 seconds. SIGTERM and SIGINT stop polling.

| Failure | Durable observation | Automatic outcome |
|---|---|---|
| Worker dies | Running task with an expired 60-second lease | Close the attempt and schedule a bounded retry, up to three attempts |
| Task deadline passes | Live task with an elapsed deadline | Terminate and fence late results |
| Publisher dies | Sending event with an expired publisher lease | Reclaim the event with a fresh token |
| Broker loses an acknowledged notification | Due queued task with no pending or sending event and an old last publication | Republish with an increasing generation and backoff |
| Worker dies before dispatch | Stale reservation with no dispatch marker | Release |
| Worker dies after dispatch or receipt | Stale dispatch or received row without observed usage | Preserve an uncertain hold and surface it to staff |
| Worker dies after recording valid usage | Observed request | Settle from its durable usage and rate snapshot |

Set `RAOS_RECOVERY_GRACE` to adjust the default 20-second lost-notification grace. Each repair advances the task generation and delays the new delivery by 2, 4 or 8 seconds. The third unsuccessful recovery generation exhausts automatic notification recovery. A live outbox or a recent publish suppresses generation creation. Periodic stale-charge inspection uses `RAOS_FINANCIAL_GRACE`, default 90 seconds and minimum 60 seconds. Human reconciliation can resolve uncertainty at any later time. Loss of the task lease cannot release such a hold.

The task and outbox use distinct locks and ownership tokens. Replicas skip rows another reconciler or dispatcher owns. Financial transitions recheck the row after acquiring its account lock. The publisher commits its lease before touching Redis. Duplicates between publish and acknowledgement are possible and task claims are idempotent.

Run `docker compose exec app python manage.py watchdog --dry-run` to inspect counts and component heartbeats. A heartbeat expires after 30 seconds. The public readiness check also probes the database and broker. Authenticated staff can inspect `/ops/status/`. During an outage the manual P1 commands remain available. [Operations runbook](OPERATIONS_RUNBOOK.md)
