# Decision log

| Decision | Reason and consequence |
|---|---|
| Use Django's test runner and PostgreSQL 16 for transactional tests | Separate thread connections exercise the real row locks. SQLite would give different behavior. |
| Publish from an explicit dispatcher command | Manual dispatch keeps P1 idle by default. Operators repeat dispatch after backoff and recover expired claims. |
| Use two independent 60-second leases | Workers fence finalization on the task row. Publishers fence acknowledgement on the outbox row. A crash between publish and acknowledgement can produce a duplicate. |
| Preserve only fixed synthetic evidence and typed results | PostgreSQL can reproduce the demo. Broker messages contain a task UUID. Later phases need separate data governance. |
| Compose is the shared developer and CI environment | Python dependencies have exact versions and hashes. Container bases have immutable digests. The app publishes one loopback port. |
| Keep audit append-only in the application service | Database administrators retain control. Tamper-evident storage and production roles require separate design. |
