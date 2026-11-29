# P3.1 implementation report

P3.1 adds expiring owner mandates for bounded inference. The default worker demonstrates the full path offline. The existing single-use smoke approval remains available in its separate operating mode. No real model or token-counting calls were made, no real credential was configured, and actual provider expenditure was **USD 0.00**.

| Revision | Identifier |
|---|---|
| Accepted P3 baseline | `c987e70a3ce187489b59fac748c853aa8389c9d6` |
| P3.1 implementation tested locally | `3a988d9c63c45d553afaa1fcb3f2758f13828401` |
| Feature branch and review target | `agent/p31-standing-authorization` → `main` |

The report follows the tested implementation in a documentation commit. PR #4 merged the initial two feature commits through `6efa48ae19e97a30717adb475d769bb8540bfed7`. The remaining feature-branch changes pin eligible role versions, enforce the input ceiling, document operation and record acceptance. [Initial PR #4](https://github.com/opencourse2020/rebillguard-agents/pull/4) · [Complete P3.1 diff from the accepted baseline](https://github.com/opencourse2020/rebillguard-agents/compare/c987e70a3ce187489b59fac748c853aa8389c9d6...agent/p31-standing-authorization)

## Implementation

| Area | Behavior |
|---|---|
| Owner authority | `apps/finance/mandates.py` validates the owner, budget, current policy, validity and typed terms at activation. A new mandate version links to its predecessor. Append-only closures record revocation and supersession. Task assignments pin a specific revision. |
| Trusted workflows | `apps/agents/eligibility.py` registers only the versioned synthetic review and its local tool. The registry supplies the role, execution scope and data class. Future workflows require a code change and separate authority. |
| Counting | The gateway checks eligibility, tariff and spending capacity before admitting a count. PostgreSQL records the attempt before transport. The SDK must serialize the entire supported input projection. Evidence binds its count, method, timestamp, response reference, expiry and margin to the inference digest, model, tariff and task. |
| Inference | Each request, including a tool follow-up, requires a fresh authorization. One transaction creates the immutable decision and the P3 provider reservation. The gateway rechecks the mandate, evidence, policy, emergency switch, incident state, lease and all caps immediately before marking dispatch. |
| Costs and recovery | Capital, daily, monthly, task, role and tier commitments use the existing account lock. Prior versions and uncertain holds count against remaining authority. The maximum uses undiscounted certified input plus full output, rounded upward with Decimal arithmetic. Receipt authentication, idempotent settlement and human billing reconciliation continue after worker loss. |
| Storage | Finance migration 0003 adds the mandate, closure, assignment, count attempt, evidence and decision, plus the exclusive proposal-or-decision constraint on provider requests. Migration 0004 protects the new history against PostgreSQL updates and deletes. Upgrading an existing P3 database preserves its approval and root-run links, uncertain state and reserved amount. |
| Deployment | Mode A defaults to fake/dry-run. Mode B uses the original individual approval and manual certification. Mode C requires the standing flag, fixed controlled transport and owner authority. The delivered real count tariff is unset. Unknown fees deny the operation before credential access. |

[Standing authorization and inactive pilot](STANDING_AUTHORIZATION.md) · [Token-count mapping and billing assumptions](TOKEN_COUNT_CERTIFICATION.md) · [Live activation guide](LIVE_PROVIDER_ACTIVATION.md)

## Reproducible checks

The November 29, 2026 local acceptance run used a clean Git archive of the implementation SHA, fresh named volumes and the isolated Compose project `raos-p31-acceptance`. Django 5.2.19, PostgreSQL 16.16, Redis 7.4.12 and the two-process Celery 5.7.0 worker ran in Compose. The managed build supplied its CA bundle as a BuildKit secret. The worker used the checked-in offline defaults.

```sh
cp .env.example .env
export COMPOSE_PROJECT_NAME=raos-p31-acceptance RAOS_LOCAL_PORT=8796
docker compose build migrate
docker compose up -d --wait
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --no-cache --check .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py migrate --check
docker compose exec -T app python manage.py showmigrations finance
docker compose exec -T app python manage.py test --settings=config.test_settings --verbosity 2
python3 tests/compose_smoke.py
python3 tests/runtime_smoke.py
python3 tests/p3_smoke.py
python3 tests/p31_smoke.py
docker compose exec -T app python manage.py watchdog --dry-run
```

| Local check | Observed result |
|---|---|
| Ruff | Lint passed. All 120 Python files passed the format check. |
| Django and migrations | System check reported zero issues. No model drift or unapplied migrations. All four finance migrations were applied. |
| PostgreSQL-backed suite | **77 passed in 45.970 seconds**, zero failed, zero skipped. All 60 prior tests and 17 new tests ran. Test database teardown succeeded. |
| Concurrency and worker loss | Two independent connections raced a shared mandate cap. One reservation won. Replacing the mandate retained the winner's exposure. A separate process was killed with SIGKILL after its durable dispatch marker. Recovery retained the decision, evidence and maximum hold. |
| Individual smoke compatibility | Transport-mocked tests exercised an exact manual certificate and single-use approval. Standing and individual requests drew on the same owner-confirmed test account. A second smoke task was denied. |
| P1 worker, broker outage and restart | Redis stopped and the publisher returned `broker_unavailable`. Task `2131a02b-3dd1-40f5-8197-e3432c103214` stayed queued, failed once with `transient`, then succeeded on attempt two. The task, both runs, three sent outbox events and audit entries matched after a full restart. |
| P2 executive | Task `d14612af-35be-4bb1-b326-a57803f10a6a` completed through the real Celery worker. Three roles used four turns and three tools, returned score 80 with a verified verdict, and denied the email action. Provider calls and spend were zero. |
| P3 recovery and accounting | Task `a08a4252-e9f5-443c-a3cf-8515039602a5` settled seven mock requests across three invocations for a synthetic USD 0.0025604000. A separate hold retained USD 0.0332800000. Overspending and commercial email were denied. After a deliberate broker outage, a separate lost notification was republished by the watchdog. Both tasks and the financial records survived recreation. |
| P3.1 standing demo | Two Celery tasks on mandate version 1 succeeded with four certificates, four decisions, four reservations and four estimated settlements totaling synthetic USD 0.0001008000. They had zero individual proposals. The loss case retained a separate USD 0.0000471000 synthetic hold. Unauthorized model, request limit, data classification, expiry and revocation each prevented a dispatch. Real count and inference request totals were both zero. |
| Watchdog | Dispatcher and reconciler healthy. Zero abandoned publishers, overdue tasks, pending approvals, repeated failures or stale charges. Two expected synthetic uncertain charges remained, one from each governed demonstration. |
| P3.1 full-stack persistence | A further `docker compose down` and `up -d --wait` preserved the standing demo status and the exact selected database fields for 4 mandate revisions, 4 closures, 6 count attempts and proofs, 5 decisions and provider requests including the hold, and 23 ledger entries. The before/after JSON matched byte for byte (SHA-256 `8fe826fe8deaa476fcabaf26965f153198e435045b80c82fd7fa35ff9c3736e5`). The restored database contained zero real accounts, mandates, counts or requests. |

During development the first standing demo sent the QA evidence reference to the qualification tool. Correcting the synthetic fixture to use the authorized reference allowed the tool follow-up and settlement to complete. The fresh acceptance run used the corrected fixture.

## Acceptance matrix

| Criterion | Result and evidence |
|---|---|
| Multiple eligible tasks under one owner mandate | Both logical tasks succeeded under revision 1 with no individual proposals. The model's tool follow-up ran in both tasks. |
| Independently authorized and financially reserved requests | Four distinct count proofs, decisions and settled commitments. Each authorization predates dispatch. A tool follow-up receives its own decision. |
| P3 individual smoke preserved | Separate tests require an independent manual bound, exact body and single-use approval. The USD 0.25 aggregate still applies to one smoke task. |
| Unknown or invalid input bounds fail closed | Missing, expired, altered and over-limit counts denied inference. Changed wire bodies, unsupported fields and a deliberately lossy SDK serialization were rejected. |
| Unknown counting fees fail closed | Unverified, positive or stale fees denied counting. A blocked real-mode request performed zero credential reads and zero transport calls. Expired inference pricing also blocked dispatch. |
| Real and synthetic authority isolated | Cross-mode, cross-scope, wrong-owner, role, model and data-class tests denied access. Real-mode tests intercepted the HTTP transports and supplied inert credentials. |
| Offline default | Fake provider, dry-run mode and disabled external actions. The multi-task test passed with socket connections set to raise on use. |
| Zero actual expenditure | The demo reported zero real counts and zero real inference requests. All monetary entries observed in the demo were synthetic. |
| Regression and integration checks | All 77 tests and four Compose smoke scripts passed on the archived implementation. |
| Hosted CI | The complete workflow passed on the tested implementation SHA, including all four Compose smokes. [GitHub Actions run 46274124960](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46274124960) |
| Architectural review | PR #4 merged at an earlier SHA. Opening a follow-up requires the signed-in GitHub review form because the environment returned HTTP 403 for PR creation. The form targets `main` and supplies the requested title. [Review changes and open the follow-up](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent/p31-standing-authorization?expand=1&title=P3.1%3A+Standing+authorization+for+bounded+autonomous+inference) |

## Limitations for activation

- The installed OpenAI SDK 3.60.0 defines the count endpoint and typed parameters. Both official documentation pages returned HTTP 403 from this environment. Live pricing, billing applicability and count equivalence on the real provider remain unverified. The fake lexical counter is valid only in simulation. [Official guide](https://developers.openai.com/api/docs/guides/token-counting) · [Official endpoint reference](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count)
- A future paid count would need its own durable financial commitment and settlement. The supported inference tariff covers standard short-context text with fixed output limits and local function tools. Unsupported pricing conditions deny dispatch. No provider invoice was available for live reconciliation.
- The pilot terms are an inactive configuration example. A real allocation requires owner-confirmed remaining funds, expenses, collected revenue and the original business period. Only the synthetic workflow is registered. Approved public business data and premium escalation require further review before any eligible use.
- A global stop or revocation takes effect at the next dispatch admission. Already dispatched requests may finish or incur charges, and their holds remain until evidence permits reconciliation. Application code and the database administrator remain trusted. [Financial governance](FINANCIAL_GOVERNANCE.md) · [Security policy](SECURITY_POLICY.md)
