# P3 implementation report

Repository `opencourse2020/rebillguard-agents` · branch `agent/p3-governance-memory` · target `main` · November 29, 2026.

Accepted P2 base `0e9e1c826d47af0fb3c662d8e1db4d51afafac72`. Implementation commit `055ead050729480df8b07c0d0277384bdb7f181f`. The report is a subsequent documentation commit so the implementation SHA can be reproduced exactly.

Actual OpenAI requests and expenditure were **zero and USD 0.00**. The worker demonstration used the official Agents SDK with an in-memory responder. The controlled HTTPS branch was exercised only with a mocked transport and an inert test credential. P4 was not started.

## Changes and interfaces

| Area | Files and interfaces |
|---|---|
| Memory | New `apps/memory/{models,services}.py` and migrations. `register_source`, `write`, `invalidate`, `retrieve`. Evidence joins a stored source revision to a memory revision. |
| Policy and approvals | New `apps/governance/{models,services,admin,views}.py` and migrations. `draft`, `activate`, `switch`, `propose`, `review`, `execute_synthetic`. The prior hard-deny action catalog remains authoritative for commercial actions. |
| Financial controls | New `apps/finance/{models,services}.py` and migrations. `authorize`, `confirm_objective`, `certify_bound`, `reserve`, `mark_dispatch`, `receive`, `observe`, `settle`, `interrupted`, `reconcile`, `review_incident`. One provider-request row owns one reservation. |
| Runtime and audit | New `apps/agents/governed_provider.py` and `apps/core/controls.py`. Updated agent accounting, limits, provider request contract, OpenAI adapter, roles, runtime and tool registry. Core models preserve the objective and its owner confirmation. |
| Recovery and health | Updated orchestration models, services, dispatcher and Celery task. New `watchdog.py` and `management/commands/{watchdog,demo_p3}.py`. Updated Compose, settings, URLs and pricing. |
| Fixtures and validation | New `workflows/{p3_demo,p3_provider_fixture}.py`, `tests/p3_smoke.py` and five P3 test modules for memory/policy, finance, process crashes, recovery and migration. Updated the manual P1 smoke's publisher isolation, explicit historical missing-rate fixture and existing CI workflow. |
| Documentation | Updated README and the project status, decision log, security policy, agent runtime, model routing, agent registry, tool registry, operations runbook and deployment guide. Added the memory, finance, approval, recovery and future activation guides and this report. |

Core migrations 0002–0003 add nullable confirmation fields, review prices and owner-confirmed status. Orchestration 0003 adds service pulses, recovery generations and last-publication time. Memory 0001 creates subjects, revisions, sources and evidence. Governance 0001–0003 add policy pointers, proposals, executions, the global switch and a PostgreSQL trigger protecting activated revisions. Finance 0001–0002 add accounts, wire-bound attestations, provider commitments, rate snapshots and ledger entries. All nine new migrations applied on a fresh database. Upgrade tests preserved a queued P1 task, prior history and linked P2 results. The P2 upgrade retained an existing start date and unknown balance, and created zero budget accounts.

## Financial and recovery invariants

- The trusted task binding carries an attempt, root, invocation, parent and sequence. Only a worker with a valid lease may reserve and mark dispatch. The account lock serializes all applicable ceilings. A receipt key is hashed at rest. Audits contain stable codes and identifiers.
- Each underlying POST, including tool follow-ups, commits a reservation and a dispatch marker. Live authorization also needs an owner-confirmed balance, an active real account, a single-use exact-body approval, an independent input-bound certificate, a supported price version and an open global switch.
- A pre-dispatch crash releases its reservation. A dispatched request without a proven charge retains its maximum exposure across UTC boundaries and retries. Authenticated usage can settle after lease loss. A stale worker cannot persist business results.
- The ledger distinguishes estimated usage cost and provider billing. An overrun records its whole cost and stops further dispatch. An unsupported observed tariff or context keeps the hold and opens an incident. Human reconciliation supplies the billing reference.
- A committed outbox row survives broker loss. The watchdog reclaims publisher and worker leases, expires deadlines and republishes lost notifications with generation and attempt bounds. A duplicate delivery still encounters the fenced task row.

[Financial governance](FINANCIAL_GOVERNANCE.md) · [Recovery and reconciliation](RECOVERY_AND_RECONCILIATION.md) · [Security policy](SECURITY_POLICY.md)

## Reproduction and local evidence

The final run used an archive of the implementation commit, a clean Compose project named `raos-p3-acceptance`, fresh named volumes, PostgreSQL 16, Redis 7 and a real Celery worker. A BuildKit CA secret supplied the cloud package mirror trust chain. The application dependency lock was unchanged.

```sh
cp .env.example .env
docker compose build migrate
docker compose up -d --wait
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --no-cache --check .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py migrate --check
docker compose exec -T app python manage.py test --settings=config.test_settings --verbosity 2
python3 tests/compose_smoke.py
python3 tests/runtime_smoke.py
python3 tests/p3_smoke.py
docker compose exec -T app python manage.py watchdog --dry-run
```

The P3 smoke invokes `demo_p3 start`, `status` and `exercise` with a fresh idempotency key. Separate checked-in tests killed subprocesses at three committed checkpoints and used independent PostgreSQL connections to race budget reservations, approval consumers, settlement and notification recovery.

| Check | Observed result |
|---|---|
| Ruff | Lint passed. All 103 Python files passed the format check. |
| Django and migrations | Zero system-check issues. No model drift, no unapplied migrations, and all nine P3 migrations present. |
| PostgreSQL test suite | 60 passed in 23.584 seconds, zero failed and zero skipped. Test database teardown succeeded. |
| P1 manual outage and retry | Task `40b31798-4dd5-477a-af29-3e6f0e4b8735` retained its queued event during outage, failed once with `transient`, then succeeded on attempt two. Three sent events and the same audit history survived recreation. |
| P2 executive | Task `4ecc5015-8736-4ba8-8c7c-6205390de7bb` completed with score 80 and a verified QA verdict. Four turns, three tools, zero provider requests and one email denial. |
| P3 executive and financial evidence | Task `7c5056da-3f72-4565-93ec-df21d19cda16` completed on its first attempt. Seven mock requests across three invocations settled USD 0.0025604000 in synthetic estimates. A separate synthetic hold retained USD 0.0332800000 and a second reservation was denied. One internal action was consumed, one rejected and commercial email denied. The real request count was zero. |
| Automatic delivery | Stopping real Redis produced `broker_unavailable` and a pending outbox row. Restarting Redis completed the task. A separate UUID-matched message was removed while the worker was stopped. The restarted watchdog republished it without an operator dispatch. |
| Full restart and health | Stack recreation preserved both tasks, their approvals, seven estimated charges and one uncertain hold. Both heartbeats were healthy. Dry-run reported zero overdue tasks, abandoned publishers, pending approvals, repeated failures or stale charges. |
| PostgreSQL outage | With the database stopped, liveness returned HTTP 200, readiness returned HTTP 503 and the broker still answered. After restoring PostgreSQL, all four readiness indicators were true. The same watchdog container recovered with restart count zero. |

During development, two test expectations needed correction. The simulation-only user's first attempted cross-scope write was denied by staff authorization before reaching evidence validation. The corrected test separately exercises both boundaries. The CSRF test now obtains its token from the signed-in admin page. A teardown also exposed an idle connection on the async ORM helper thread. The worker now returns thread-sensitive ORM operations to the synchronous Celery thread. The final test database was destroyed successfully.

## Acceptance criteria

| # | Requirement | Evidence |
|---:|---|---|
| 1 | Verified memory and provenance | Stored source digests, conflicting-evidence rejection and explicit revision/supersession tests passed. |
| 2 | Scoped, bounded memory tools | Scope, expiry, invalidation, result bytes/count and instruction-injection tests passed. |
| 3 | Versioned fail-closed policy | Draft activation requires operator authority. Model and database reject edits to activated revisions. Unknown actions are denied. |
| 4 | No self-approval | A proposer cannot review its own action. The runtime tool surface contains no approval control. |
| 5 | Single-use approval | Four competing PostgreSQL consumers produced one execution row. |
| 6 | Budget concurrency | Distinct tasks racing the same capital pool could not oversubscribe it. UTC, task, action, role, tier and premium checks passed. |
| 7 | Durable dispatch accounting | Each of seven observed mock SDK POSTs had its own persisted reservation, marker, receipt, usage and estimate. |
| 8 | Uncertain exposure retained | Process death, response loss and UTC rollover tests retained exposure. The hold survived stack recreation. |
| 9 | Duplicate settlement prevented | Competing settlers returned the same cost with one settlement entry. Repeated bill reconciliation was idempotent. |
| 10 | Offline default | No keys were mounted, no real requests were recorded and the P2 worker still ran locally. |
| 11 | Controlled adapter | Mocked fixed-destination test required independent, digest-bound authority, consumed it once and denied a repeat. |
| 12 | Automatic task recovery | Deadline, expired task/publisher lease, lost broker message and stale-output tests passed. |
| 13 | Continuous dispatch | A real Redis outage recovered automatically. Restarting the watchdog recovered a dropped notification. |
| 14 | Operational health | Dependency checks, component heartbeats, authenticated counters and unauthenticated access boundaries exercised. |
| 15 | Historical data | Explicit P1 and P2 upgrade tests preserved identities, history, business period and unknown financial authority. |
| 16 | Regression tests | Final automated suite and P1, P2 and P3 Compose smoke results above. |
| 17 | Synthetic demonstration | Verified memory, three roles, seven requests, overspend denial, approvals, rejected email and retained hold. |
| 18 | Documentation | Nine project guides updated. Six P3 documents added, including this report. |
| 19 | Hosted Actions | Implementation commit passed the hosted foundation, runtime and governance workflow. [GitHub Actions run 46266684746](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46266684746) |
| 20 | Feature branch and review PR | Branch pushed and verified. The environment blocked PR creation. The requested comparison fallback is available below. |

## Review and limitations

The intended open PR title is **P3: Persistent memory, financial governance and autonomous recovery**. The active cloud network policy excludes `api.github.com`. Both the ordinary and escalated `gh pr create` attempts returned HTTP 403 on GraphQL. The branch comparison returned HTTP 200. No PR number was assigned, and the branch was not merged. [Open the P3 comparison against main](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent/p3-governance-memory?expand=1&title=P3%3A%20Persistent%20memory%2C%20financial%20governance%20and%20autonomous%20recovery)

The business period, remaining capital, real expenses and collected revenue still need owner confirmation. The supplied rate verification covers standard short-context text on November 29, 2026. Input-bound evidence for an actual provider request, live behavior and an external invoice remain unverified. The global switch can stop new dispatches. A previously dispatched request may still complete. Application identities and the database administrator are trusted. Production audit roles, secret provisioning, egress policy and external billing evidence require separate deployment work. [Future activation prerequisites](LIVE_PROVIDER_ACTIVATION.md)
