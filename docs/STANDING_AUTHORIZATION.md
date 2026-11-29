# Standing authorization

A standing mandate lets an owner approve a bounded category of inference once. PostgreSQL still makes a financial authorization decision for every underlying Responses POST. The original P3.1 workflow is `demo_standing_review`, version 1, in scope `synthetic-standing-demo`. The original demonstration's typed input accepts the fixed synthetic LTL fixture. It can call the local qualification tool and return a classification. The registry determines data classification from the trusted workflow. Agent input cannot register a workflow or label customer data as public.

| Mode | How the worker selects authority | Transport |
|---|---|---|
| A. Offline simulation | Default dry-run environment. A synthetic task assignment can exercise the complete standing path. | Deterministic fixtures and in-memory OpenAI transports |
| B. Individual live smoke | P3 governed task, `RAOS_MODE=live_authorized`, exact approved body, separate manual certificate and single-use approval | Existing fixed Responses gateway, one smoke task, USD 0.25 aggregate |
| C. Standing live inference | `RAOS_MODE=standing_authorized`, controlled provider, explicit assignment to a real mandate and all per-request checks | Fixed count and inference endpoints. P4.1 records reviewed zero-fee terms. The default leaves live count admission disabled. |

Both live modes require `RAOS_PROVIDER=openai_controlled` and `RAOS_EXTERNAL_ACTIONS=disabled`. A task stays pinned to its assigned mandate and account throughout retries. A synthetic assignment always selects the mocked transport. Choosing a live mode confers zero authority by itself.

## Commercial workflow registration

P4.1 registers four role versions for each of two scopes. The eligibility service checks the pinned role, scope, approved batch and matching research task. Synthetic commercial work uses a synthetic account and the in-memory Responses transport. Public commercial work has a separate classification and its governed dispatch remains disabled in this release. Confidential customer information has no eligible classification or role. [Agent registry](AGENT_REGISTRY.md)

## What the owner approves

`apps.finance.mandates.activate(user, account, policy_version, terms, effective_at=…, expires_at=…, replaces=…)` creates an immutable revision. It records the owner, approval time, validity interval, predecessor, budget account, policy version, full terms and canonical digest. The policy scope identifies the authorized workflow scope. The same confirmed real pool can fund a separately scoped mandate and the P3 smoke. All charges still share the underlying capital, daily, monthly, task, role and tier constraints.

Activation requires an active policy permitting both `provider.responses` and `provider.input_tokens` in its standing clause. Deny entries override the clause. Real activation requires the account owner with both capital and mandate permissions, a current original business period, reconciled finance fields and an active account within the confirmed remaining balance. Synthetic reviewers operate only on synthetic accounts. Each revision must fit its account limits and validity.

| Inactive pilot example | Limit |
|---|---|
| Validity | 30 days |
| Aggregate / UTC month / UTC day | USD 20 / 20 / 2 |
| Routine and standard / advanced task | USD 0.10 / 0.50 |
| Models and reasoning | Luna low, Sol medium. Premium requires a separate approval and is excluded from this standing registry. |
| Input including safety margin / output | 8,192 / 512 tokens |
| Counts and inferences | Up to 8 inference requests and 8 count attempts per logical task across retries. Up to 60 count attempts per account in a rolling minute. |
| Data | Synthetic or approved public business information in the example terms. The P3.1 workflow produces synthetic data. P4.1 registers separate public workflow definitions with live dispatch disabled. |
| Destinations | Exact HTTPS Responses and input-count endpoints |
| Business actions | Denied |

`pilot_terms()` returns configuration. No migration creates a policy, mandate, budget or real certificate. The synthetic demonstration lowers the per-task limit to two. From a running offline Compose stack, `python3 tests/p31_smoke.py` waits for the worker, exercises the limit and verifies the ledger. For step-by-step inspection, use a fresh key with `docker compose exec app python manage.py demo_p31 start --key example`, then repeat `status --key example` under the same management command until both tasks show `succeeded`. Run `exercise --key example` to reproduce the denial and worker-loss scenarios. The separate PostgreSQL process-death test uses an actual SIGKILL.

## Dispatch and revocation

The trusted assignment service commits the original task, outbox event and mandate link together. For each SDK call the gateway checks the lease, registered role/version, model route, capabilities, data class, destinations, current policy, mandate, kill switch, price table and financial incident state. A count attempt debits its count allowance before transport. The resulting evidence identifies that exact body and projection.

Inside the reservation transaction, the account lock serializes all applicable spending checks. The gateway inserts an immutable `StandingDecision` with the mandate version reference and digest, exact request digest, evidence and USD maximum. Each reservation references exactly one standing decision or one P3 proposal. Immediately before inference, the gateway repeats the authority and financial checks and commits the dispatch marker before the network handoff. Late responses use the existing authenticated receipt and settlement path.

`revoke(user, mandate)` appends a closure. Replacement requires the prior revision ID and appends a supersession record. Effective state follows the closure and validity interval. Old assignments never move automatically to a new revision. New tasks can use a replacement that the owner explicitly activates. Historical commitments, count attempts and UTC exposure remain visible across replacement. Open holds carry across UTC day and month changes. Billing reconciliation and account incident review retain the P3 controls.

PostgreSQL rejects ordinary updates and deletes of mandates, closures, assignments, count attempts, evidence and authorization decisions. Audit metadata records identifiers, digests and stable outcomes. Application code and the database administrator remain trusted. A global stop or revocation blocks a new dispatch when its authorization transaction runs. A request already marked dispatched can complete or incur a charge. [Financial governance](FINANCIAL_GOVERNANCE.md) · [Token certification](TOKEN_COUNT_CERTIFICATION.md)
