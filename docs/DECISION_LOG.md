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

## P3 governance and recovery

| Decision | Reason and consequence |
|---|---|
| Keep source-backed memory revisions in PostgreSQL | Subject locking, explicit supersession and validity filters preserve history without embeddings. Agent conclusions remain pending until trusted review. |
| Activate a hashed policy through a scope pointer | Human review and a PostgreSQL update/delete trigger protect activated versions. The global switch fences new dispatch. |
| Bind approvals to the complete reviewed action | Current policy, expiry, digest and a one-to-one execution row are checked while locked. A synthetic task grant caps its inner calls. A future real approval covers one exact wire body. |
| Use a provider request row as the reservation | Its dispatch marker survives a worker crash. A separate receipt capability authenticates responses after lease loss. Uniform account locking covers all limits. |
| Carry unresolved exposure across UTC resets | An open hold remains committed even when the calendar day or month changes. A known overrun blocks new dispatch. |
| Require reviewed proof for a real input bound | The complete wire digest covers prompt, schema, tools and follow-ups. Standard short-context pricing has a finite local review window. No real authority or certificate is seeded. |
| Poll the existing outbox and reconcile in one service | Separate heartbeats, bounded batches, generation-aware retries and existing lease fences allow automatic recovery with concurrent replicas. |

## P3.1 standing authorization

| Decision | Reason and consequence |
|---|---|
| Pin each eligible task to an owner-approved mandate revision | Only trusted code registers a workflow and its data class. Explicit replacement or revocation preserves the history and closes the old revision to further dispatch. |
| Bind each standing request to an independent decision and reservation | A single mandate can serve several tasks. The account lock serializes both authorization modes against the same real funds, while the P3 individual smoke retains its separate USD 0.25 ceiling. |
| Use the installed Responses count contract with a strict field mapping | Evidence binds the full inference digest to the count, model, tariff, margin and expiry. Unknown fields, changed SDK serialization and expired evidence close dispatch. |
| Keep live count billing unverified | Real counts stay disabled until the applicable terms are independently reviewed. Paid counting would require durable accounting for the count itself. Only deterministic or transport-mocked counting ran in this phase. |
| Charge count attempts to a durable allowance and retain dispatched inference exposure | Worker death and retries cannot reset the logical task's count, spend or uncertain holds. A verified late receipt can still settle the financial record. |

## P4.1 prospect CRM

| Decision | Reason and consequence |
|---|---|
| Preserve source rows and resolve identities conservatively | Strong IDs need a consistent name or alias. Weak matches open review and never merge automatically. One PostgreSQL lock per scope protects deduplication and eligibility against concurrent writes. |
| Use evidence IDs and deterministic weights | Current independently verified evidence supplies the score. Source, suppression, identity and current operating gates determine eligibility. A separate review job recomputes the assessment before promotion. |
| Commit CRM phase writes with fenced task finalization | The existing outbox and lease recovery provide idempotent phase execution without a new orchestration engine. |
| Use a normalized FMCSA file contract and mocked website transport | The agency schema was inaccessible here. The adapter retains unknown statuses and supplies no LTL credit for registration. The public live transport remains disabled. |
| Record reviewed zero-fee counting separately from activation | The dated official tariff is stored with applicability and expiry. Default policy keeps live count admission disabled. |

## P4.2 governed communications

| Decision | Reason and consequence |
|---|---|
| Keep exact-purpose consent separate from CRM qualification and campaign enrollment | Published addresses, inferred fit, personal recommendations and human approval alone leave Gmail release denied |
| Use the CRM scope lock for eligibility and a PostgreSQL journal for each logical transmission | Concurrent workers share one handoff decision. A crash after the dispatch marker preserves uncertainty and requires positive reconciliation |
| Minimize Gmail data and keep private mail outside model workflows | A dedicated label, exact CRM participants, separate scopes and identity verification bound access. Only synthetic data can enter the five communication roles |
| Require a current human-attested policy and evidence-bound copy | A changed payload, thread, permission, campaign, legal sender or policy blocks release. Enterprise campaigns require separate authority |
| Separate acceptance from delivery and commercial outcomes | The Sent record can reconcile a handoff. Delivery, review submissions, collected revenue and customers require their own evidence |
| Keep the pilot inactive | There was no real OAuth, Gmail traffic, paid model execution, capital allocation or new business period. Current external policy and live account evidence require owner review |

## P4.3-A — bind the local experiment to one task and image

Use the existing P3.1 synthetic standing workflow and financial gateway. A canonical mandate-derived task key, account lock and assignment check make repeat enqueue idempotent. Limit the owner allocation to USD 0.25 and two inference requests. Close the mandate on terminal execution and preserve uncertain commitments. Store the build identity at assignment and verify it at execution. The worker uses an internal network and a dedicated fixed-destination TLS relay. Owner-side filtering of the relay uplink remains required. Preserve P4.2 review findings as prerequisites for Gmail activation. [Operator procedure](P43A_SMOKE_TEST_RUNBOOK.md) · [Deployment guide](P43A_LOCAL_ACTIVATION_GUIDE.md)
