# Decision log

| Decision | Reason and consequence |
|---|---|
| Use Django's test runner and PostgreSQL 16 for transactional tests | Separate thread connections exercise the real row locks. SQLite would give different behavior. |
| Publish from an explicit dispatcher command | Manual dispatch keeps P1 idle by default. Operators repeat dispatch after backoff and recover expired claims. |
| Use two independent 60-second leases | Workers fence finalization on the task row. Publishers fence acknowledgement on the outbox row. A crash between publish and acknowledgement can produce a duplicate. |
| Preserve only fixed synthetic evidence and typed results | PostgreSQL can reproduce the demo. Broker messages contain a task UUID. Later phases need separate data governance. |
| Compose is the shared developer and CI environment | Python dependencies have exact versions and hashes. Container bases have immutable digests. The app publishes one loopback port. |
| Keep audit append-only in the application service | Database administrators retain control. Tamper-evident storage and production roles require separate design. |

## P2 runtime

| Decision | Reason and consequence |
|---|---|
| Use application-managed, sequential delegation inside one durable attempt | One shared budget and one fencing token protect the whole tree. Each completed child gets a linked AgentRun. Interrupted in-memory child telemetry can be lost before commit. |
| Pin roles, prompts, tools and edges in code | Stored definitions can be validated without importing database-supplied names. A versioned P2 prospect role adds tools while preserving the P1 role and payload digest. |
| Separate hypothetical routing from provider selection | Role, complexity, capabilities and limits determine the recorded route. All worker executions use the fake adapter. |
| Use the real Agents Runner with a mock Responses transport for SDK tests | Tests exercise serialization, tool callbacks, typed output, refusal handling and usage without credentials, sockets or cost. |
| Record exclusive per-role usage | Planning and synthesis belong to the executive. Adding the three run rows yields the attempt total without charging for children twice. |
| Keep the 60-second lease | A 45-second execution budget, 50-second soft limit and 55-second hard limit leave room for fenced finalization. The existing outbox recovery remains available. |
