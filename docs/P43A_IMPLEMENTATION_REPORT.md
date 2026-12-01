# P4.3-A controlled inference activation

Stage A prepares the owner's isolated local experiment. During implementation there were zero real OpenAI count or inference calls, zero Gmail calls, zero emails and **USD 0.00 actual experiment expenditure**. No owner financial authority was activated in a persistent deployment. Original expenses, revenue, remaining balance and period are unknown here. Financial rows created in the automated tests exist only in a disposable PostgreSQL test database.

| Revision | SHA |
|---|---|
| Accepted P4.2 base | `c20c08d4831998489c3903838bc07624f27cf1e0` |
| Final implementation | `3f82cb18a1a94e87b79a77cf27a242893c35b2dc` |
| Local deployment exercise | `75a232a388bced118ee9761acab181d7e6335c97` |

## Implementation

| Area | Files and outcome |
|---|---|
| Deployment | `compose.p43a.yaml`, `ops/p43a`, `ops/openai_tunnel.py`, `ops/pilot_ui.py`, `.dockerignore`, `.gitignore`. Dedicated project and volumes, loopback admin, worker-only credential, fixed CONNECT destination and one verified image across services |
| Workflow and governance | `apps/finance/mandates.py`, `apps/finance/pilot.py`, `apps/finance/management/commands/live_pilot.py` and management package initializers. Owner authentication, original objective confirmation, standing policy, expiring allocation, one idempotent task, offline preflight and allowlisted evidence output |
| Provider and accounting | `apps/agents/governed_provider.py`, `apps/agents/provider_transport.py`, `apps/finance/counting.py`, `apps/finance/services.py`. Existing SDK serialization, count evidence, durable reservations, settlement and unresolved exposure. A second pilot count requires a settled earlier request. The pilot rejects individual authority |
| Orchestration | `apps/orchestration/services.py`, `tasks.py`, `watchdog.py`, `config/celery.py`, `config/settings.py`. Worker and dispatcher heartbeats, worker-side revalidation, build binding and closure on terminal outcomes including worker loss |
| Verification | `tests/test_p43a.py`, `tests/p43a_config.py`, `.github/workflows/p1.yml`. PostgreSQL races, mocked SDK transports, release failures, synthetic lost-response exposure and resolved Compose topology |
| P4.2 integration fixture | `apps/communications/demo.py`, `apps/communications/policy.py`, `tests/test_p42.py`. The mock controls the Chicago opening-hours clock. Policy activation, draft expiry, daily accounting and reply timestamps follow the actual event chronology |
| Operator material | Local activation guide, smoke runbook and this report. Updates to live provider activation, deployment guide, operations runbook, project status and decision log |

No schema migration or dependency change was required. The optional single-task flag uses the existing versioned mandate JSON. Historical mandates retain their stored digest and behavior. The pilot reuses the registered synthetic `demo_standing_review` workflow and local qualification tool.

## Verification

The final implementation passed **142 PostgreSQL tests** in 150.102 seconds (134 existing and eight new). The first run exposed a test-clock mismatch in three new cases. Their synthetic task due times now use the same fixture clock as mandate validity. Production time checks and all prior tests were preserved. Ruff lint and formatting passed, Django reported zero system-check issues, the migration drift check found no changes, and applied migrations were current.

| Existing local smoke | Observed result |
|---|---|
| P1 Compose | Redis outage retained the pending task. Redelivery completed on the second attempt. Task, runs, audit and outbox matched after recreation |
| P2 runtime | Three-role synthetic review succeeded with a denied external action and USD 0.00 spend |
| P3 finance | Seven synthetic settlements, one uncertain hold, overspend denied, zero real requests. Worker recovery and restart evidence matched |
| P3.1 standing | Four mock counts, decisions and settlements across two tasks. Five denial cases and one uncertain hold, zero real counts and requests |
| P4.1 CRM | 21 fixture records imported, 19 research completions, 58 mock counts and settlements, zero real model or research requests |
| P4.2 communications | 16 conversations, 18 messages, three provider acceptances in the mock, one cancelled follow-up. Restart persistence passed. Zero actual emails or expenditure |

The new end-to-end test executed the standing worker against two mocked count and two mocked Responses handoffs. It persisted two certified bounds and verified structured output and evidence, observed tokens and pending billing. Re-enqueue and Celery redelivery produced no additional requests. A timeout retained the reserved amount. An unexpected registered model was recorded, its charge stayed uncertain, and the mandate closed. Concurrent enqueue attempts returned the same task. Credential permissions, unavailable workers, invalid pricing and tariff, stale authority, global stop, disabled external actions and mismatched builds have independent denial coverage.

The isolated CI steps identified the P4.2 communication demo as the failing integration. A Friday-evening regression test reproduced `governance_policy_denied` with the original fixture. Rewinding the global clock to 11:10 placed release before the fixture policy became effective. The corrected mock changes only the Chicago opening-hours clock, and its three authorized mock receipts retain their actual fixture dispatch timestamps. The original six integration scripts and their assertions were preserved.

## Acceptance

| Stage A criterion | Evidence |
|---|---|
| Isolated deployment | Dedicated Compose project, separate PostgreSQL/Redis volumes, private worker, loopback UI, relay destination and image-ID checks. See the deployment verification below |
| Existing offline behavior | Baseline Compose retained. Six smoke scripts ran against PostgreSQL, Redis and Celery |
| Authorized offline preflight | Passed with synthetic financial facts and a placeholder credential in a disposable test database |
| Invalid configuration denied | Model routing, reviewed tariffs, secret, authority, build and health gates exercised. The live project remains unverified |
| Single task and financial limits | Owner mandate, UTC expiry, locked assignment, two requests, USD 0.25 maximum aggregate, 512 output tokens, terminal closure and retained uncertain charges |
| Existing and new automation | 142 PostgreSQL tests passed. No SQLite concurrency substitute |
| Hosted CI | See publication evidence below |
| Owner procedure | [Deployment and secret provisioning](P43A_LOCAL_ACTIVATION_GUIDE.md) · [Authorization, inspection, stop and shutdown](P43A_SMOKE_TEST_RUNBOOK.md) |
| Actual Stage A expenditure | USD 0.00. No real provider traffic or persistent spending grant |

## External evidence and limits

The official OpenAI Agents Python SDK documentation at tag `v0.26.0` recommends the Responses model path. The locked `openai-agents==0.26.0` and `openai==3.60.0` serialize the tested request and typed input count. The generated SDK posts to `/responses/input_tokens`. The direct Help Center and web reference requests returned HTTP 403 from this environment. The architect's November 30 confirmation and existing dated evidence support the zero-fee count revision. Both tariff and pricing retain their original December 29, 2026 review deadline. [Official SDK documentation](https://github.com/openai/openai-agents-python/blob/v0.26.0/docs/models/index.md) · [Token-count source](https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens) · [Count certification](TOKEN_COUNT_CERTIFICATION.md)

Account-specific Luna access, actual token counts, real Responses schema behavior, observed provider cost, invoice reconciliation, owner firewall enforcement and Windows Docker Desktop behavior require owner-side verification. The historical P4.2 mixed-image problem is addressed by revision-labeled Git-archive builds, actual image-ID comparisons and the task build check. Before Gmail live dispatch or reconciliation, remove provider I/O from open database transactions and verify the uncertainty boundary. Before accepting new inbound inquiries, resolve the approved-participant filter. Gmail stays disabled.

## Deployment verification

The local owner wrapper built the deployment exercise revision as image `sha256:1c100e73105eeed1075791e2604a5926adfb7b3243213a00dfdcebe1c3182e6c`. Docker inspection returned that exact ID for migrate, app, worker, watchdog and egress. The protected-file check accepted an inert placeholder with mode 0600 in the worker. Fresh worker, dispatcher and reconciler heartbeats were present. The deployment database contained zero real pools, mandates, count attempts and provider reservations. The relay returned HTTP 403 for an unapproved test destination before attempting an upstream connection.

On this rootless Docker engine, an internal-only bridge initially omitted the published admin port. The verified host forwarder now binds `127.0.0.1:8883` and reaches the private application using its pinned container ID. The admin returned HTTP 200. Readiness reported true for database, broker, dispatcher and reconciler. The pilot was exercised with isolated volumes and no original production connections.

## Publication

Hosted GitHub Actions succeeded for implementation SHA `3f82cb18a1a94e87b79a77cf27a242893c35b2dc`. The run passed the PostgreSQL suite, Django and migration checks, Ruff, pilot topology and all six original integration smoke scripts, including the repaired P4.2 demonstration. [Hosted CI result](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46603536442)

Branch `agent/p43a-live-validation` was pushed for architectural review. The environment denied the GitHub GraphQL PR creation request with HTTP 403. The comparison page returned HTTP 200 and targets `main` with the requested title. Stage B remains pending separate owner authorization. [Review comparison](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent%2Fp43a-live-validation?expand=1&title=P4.3-A%3A%20Controlled%20local%20live-inference%20activation)
