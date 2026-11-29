# Financial governance

The business objective remains USD 12,000 in revenue with an original USD 1,000 capital cap. The first completed review is free and each subsequent review is USD 99. Remaining capital, revenue collected, existing expenses and the business period start and end are nullable. The P3 migrations preserve earlier values. A local demo creates a separate synthetic account with no business-objective reference.

## Authority and commitments

Only a staff principal with `finance.authorize_capital` can confirm the actual objective and activate real authority. Confirmation records the owner, timestamp and a new objective version. An already recorded period must match. The single real capital pool must fit the confirmed available funds. The account has an expiry, active flag and incident stop. A simulation-only principal has access to synthetic fixtures.

| Scope | Example ceiling in USD |
|---|---:|
| Initial validation allocation | 100 |
| Calendar month in UTC | 40 |
| Calendar day in UTC | 2 |
| Routine or standard task | 0.10 |
| Complex task | 0.50 |
| Future single smoke task, across all wire calls | 0.25 |
| Delivered live authority | 0 |

P3.1 adds a second way for the owner to authorize inference from the same real capital pool. The existing USD 0.25 limit still covers all individual smoke requests on their single logical task. The standing path has its own expiring mandate and task ceilings. Both paths consume the common account limits. An inactive example allows USD 20 total, USD 20 per UTC month, USD 2 per UTC day and USD 0.10 per routine task or USD 0.50 per advanced task. Only the synthetic demonstration workflow is eligible. [Standing authorization](STANDING_AUTHORIZATION.md)

A request must fit all applicable ceilings at once. The account row serializes the capital, monthly, daily, logical task across retries, optional role and tier, and reviewed action limits. Each scope subtracts committed cost for its matching rows. Every open or uncertain hold counts in every applicable time window regardless of its creation date. Settled costs enter the UTC window containing the first settlement. A subsequent bill replaces the estimate at that settlement date. Released rows contribute zero. A premium reservation occupies the one escalation slot for the entire logical task until provably released. The current runtime router keeps automatic escalation closed.

## Per-request journal

| Durable state | Meaning | Budget treatment |
|---|---|---|
| `reserved` | Authority committed before any transport handoff | Full maximum |
| `dispatched` | Dispatch marker committed before network ownership | Full maximum |
| `received` | Authenticated response ID recorded | Full maximum |
| `observed` | Authenticated usage recorded using the reserved model | Full maximum until settlement |
| `estimated` | Cost computed from the saved rate snapshot and observed usage | Full estimate |
| `billed` | Authorized human reconciled against a billing reference | Reconciled amount |
| `released` | Application can prove dispatch never started | Zero |
| `uncertain` | Dispatch may have incurred charges | Full maximum until evidence arrives |

`reserve` binds the task, root, attempt, invocation, parent, sequence, model, role, tier, pricing version, exact wire digest and maximum to one commitment. `mark_dispatch` rechecks authority, budget, policy, live mode, lease, expiry and digest. A uniqueness constraint prevents reusing the invocation sequence. The transport receives a random per-request receipt capability. PostgreSQL stores its hash. Receiving a response and recording usage require that capability, the associated response ID and the expected model. Settlement resumes from the authenticated observation even after a worker loses its lease. Business outputs still require the owning lease.

Per-request ledger entries record each transition once. Estimated cost uses Decimal arithmetic with ten decimal places of storage. Input includes cached input and total output includes reasoning tokens. Missing or unsupported usage leaves a hold. An overrun records the entire cost, opens an incident and closes the account to new dispatch. An operator uses `reconcile(user, request_id, amount, billing_reference)` to record a bill, then an authorized owner can review the incident. Human billing reconciliation is a separate source of evidence from SDK usage. Ledger and audit writes are append-only in application workflows.

For standing requests, the reservation also binds one immutable authorization decision to the mandate revision, exact wire digest and short-lived count evidence. The estimate reserves the certified input including a safety margin at the uncached rate and all configured output tokens. Replacing a mandate retains prior commitments. Count attempts have separate durable records and rate limits. Live counting requires independently verified billing conditions. [Token-count certification](TOKEN_COUNT_CERTIFICATION.md)

The simulation uses the supplied November 29, 2026 tariff as its fixed price date. Future live requests must have current standard rates and an independently certified full-request upper bound. [Routing and rates](MODEL_ROUTING.md) · [Live activation](LIVE_PROVIDER_ACTIVATION.md)
