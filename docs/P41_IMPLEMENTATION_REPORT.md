# P4.1 implementation report

P4.1 adds a persistent prospect CRM and an offline research pipeline for RebillGuard's LTL brokerage and 3PL market. The release preserves the original business objective, pricing and historical financial controls. It performed **zero live research requests, zero real model or counting requests and USD 0.00 actual provider spend**.

| Revision | Identifier |
|---|---|
| Accepted P3.1 baseline | `2ae80c487e9df7fcbf5ef97135aab75fc40509e4` |
| Tested implementation | `1ed25c221b31487c8755a8891d3659fc6f1fd72d` |
| Branch and target | `agent/p41-prospecting-crm` → `main` |

This report is committed after the tested implementation to preserve reproducibility.

## Changes

- `apps/crm` owns scoped prospects, strong identifiers, source rows, evidence, published contacts, assessments, verification, status history, research jobs, prior contacts and suppression. The only new database migration is `crm.0001_initial`.
- CSV, normalized FMCSA files, approved company-domain seeds and fixtures share a typed discovery interface. A PostgreSQL advisory lock protects concurrent imports. Ambiguous identities hold prospects for review.
- Market intelligence, prospecting, qualification and independent verification use pinned roles, bounded CRM tools and the existing task engine. A fenced phase commit writes its outcome and the next outbox event in the same transaction.
- The deterministic six-component score uses current verified evidence. Promotion rechecks the verified assessment, source, freshness, suppression, duplicate and prior contact gates. Historical opt-outs and hard bounces feed suppression and contact state.
- The CRM integrates with P3 scoped memory by referencing CRM records. The demonstration uses P3.1 standing authorization with in-memory SDK/count transports. The documented zero-fee count tariff has an inactive revision selector and an explicit review expiry.

[CRM design](CRM_DESIGN.md) · [Prospecting workflow](PROSPECTING_WORKFLOW.md) · [Qualification policy](PROSPECT_QUALIFICATION.md) · [Research source policy](RESEARCH_SOURCE_POLICY.md)

## Validation and reproduction

The acceptance run started from a clean archive of the implementation commit and fresh PostgreSQL 16 and Redis 7 volumes in Compose. The runtime used the checked-in offline settings and the two-process Celery worker. The managed build used the host CA bundle as a BuildKit secret.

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
python3 tests/p31_smoke.py
python3 tests/p41_smoke.py
```

| Check | Observed result |
|---|---|
| Ruff, Django and migration | All 150 Python files passed Ruff lint and formatting. Django reported zero issues. Migration drift and unapplied migration checks were clean. `crm.0001_initial` was applied. |
| PostgreSQL suite | **96 passed in 118.486 seconds**, zero failed and zero skipped. The suite ran all 77 prior tests and 19 P4.1 tests. Test database teardown succeeded. |
| Prior integration scripts | P1 retained its outbox during Redis outage, succeeded on retry and survived recreation. P2 completed three role runs and returned score 80. P3 settled seven mock calls, retained its uncertain hold and recovered a dropped notification. P3.1 completed two standing-authorized tasks with four mocked settlements. All four scripts passed. |
| Batch worker and retry | The P4.1 smoke stopped the Celery worker, queued the batch, committed one research claim and expired that lease. The watchdog recovered the job, which completed on attempt two. The 58 batch jobs all reached successful terminal states. The dry-run watchdog reported healthy dispatcher and reconciler heartbeats, zero overdue tasks and zero stale charges. |
| Archive and restart | P1 and P3 preserved task and financial records through full Compose recreation. A further P4.1 recreation produced a byte-for-byte match for the batch summary and selected database fields covering 21 intake rows, 143 proofs, 16 contacts, 19 assessments, 19 verdicts, 58 tasks, 59 outbox events, 58 count attempts and 58 commitments. Snapshot SHA-256 `383f5cd37fae4897f1fa9c6f06ad839c73de67c82473f963c68bc048c34e5672`. |

The first development demo exposed a P3 memory source label length limit. CRM memory now stores the compact form of the same UUID in that field. The initial isolated test run also exposed a transactional test-fixture setup issue. The workflow tests now initialize the emergency switch the same way as the P3.1 transaction tests. Production initialization remains in the existing migration.

## Synthetic batch results

| Batch metric | Observed |
|---|---:|
| Candidate rows | 21 |
| Confirmed duplicates / unresolved identity conflicts | 1 / 1 |
| Company research completed | 19 |
| Outreach-ready priority A / priority B | 5 / 3 |
| Rejected or blocked companies | 11 |
| Previously contacted / suppressed | 1 / 1 |
| Companies missing current evidence | 7 |
| Successful mock counts / estimated settlements | 58 / 58 |
| Synthetic estimated inference cost | USD 0.0118260000 |
| Real research and inference requests / actual spend | 0 / USD 0.00 |

The fresh local batch was `8242523c-1088-435d-9a80-396ec7480f42`. The research task for Aster recovered on its second attempt. Thistle's untrusted page instructions generated no extra evidence or action. Kelp's stale observations scored zero.

The 21 input rows include 19 distinct company jobs, one corroborated duplicate and one held identity conflict. The sample includes full and limited LTL, truckload-only, active and inactive businesses, public role contacts, missing contacts, prior outreach, opt-out, stale evidence and untrusted page instructions. All identities and contacts use synthetic fixtures. The summary counts priority A and B only among prospects that pass current outreach eligibility.

## Acceptance matrix

| # | Criterion | Result |
|---:|---|---|
| 1 | Persistent CRM | PostgreSQL schema, separate prospect identity and staff inspection. |
| 2 | Validated and idempotent candidate imports | Schema failures roll back. Tests cover source replay, alias matching and a concurrent import race. |
| 3 | Provenance for material claims | Scoring uses scoped verified evidence with source, observation time and expiry. Imported registration confers no LTL credit. |
| 4 | Reproducible deterministic score | Six bounded components. The suite checks the score and expected eligibility for each of 19 labeled companies. |
| 5 | Duplicate and suppression controls | Unresolved identity conflict, opt-outs, hard bounces and prior contact block readiness. |
| 6 | Market, prospecting and qualification roles | All roles and the independent reviewer have pinned role and prompt versions in two registry scopes. |
| 7 | Independent verification | The dedicated verification job recomputes the assessment. An operator reviewer must differ from the assessor. |
| 8 | Safe historical outreach | Scoped file intake retains unknown dates and outcomes, deduplicates replay and creates suppression. |
| 9 | Recoverable research batches | The watchdog recovered an expired claim after worker interruption. The retried prospect and the other 18 company jobs completed with one assessment each. The batch and its records survived full Compose recreation. |
| 10 | Standing authorization | The synthetic batch obtained count evidence and a separate standing decision for each underlying mocked inference. |
| 11 | Live access and spending disabled | Zero actual spend. No real provider calls or research transport. P3's individual approval remains limited to one USD 0.25 smoke task. |
| 12 | Existing and new tests | 96 tests passed, including the complete P1–P3.1 regression suite, PostgreSQL concurrency, historical import, source and network admission, lifecycle and standing accounting. |
| 13 | Twenty-candidate demonstration | 21 synthetic candidates entered intake, 19 company research tasks completed and 8 prospects passed eligibility. One input deduplicated and one identity conflict was held. |
| 14 | Hosted CI | The hosted workflow passed on the tested implementation, including all five Compose smoke scripts. [GitHub Actions run 46279701067](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46279701067) |
| 15 | Documentation and review | The five requested documents and registry updates are in the feature branch. Both attempts to create a PR returned HTTP 403 from GitHub's API in this environment. The comparison targets `main` with the requested title. [Open the P4.1 review PR](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent/p41-prospecting-crm?expand=1&title=P4.1%3A%20Market%20intelligence%2C%20prospecting%20and%20CRM%20foundation&body=Adds%20scoped%20CRM%20intake%2C%20deterministic%20qualification%2C%20independent%20review%2C%20historical%20outreach%2C%20and%20a%20durable%20offline%20prospecting%20batch.%20The%20synthetic%20fixture%20runs%20through%20the%20existing%20standing-authorization%20gateway.%20Keep%20this%20PR%20open%20for%20architectural%20review.) |

## Integration limits

The cloud environment denied access to the official FMCSA schema endpoints. The local adapter uses the documented normalized intake contract and preserves raw labels and unknowns. Actual agency mapping requires review of the upstream data dictionary. [Source policy](RESEARCH_SOURCE_POLICY.md)

The website retrieval boundary and fixture parser use in-memory transports. Live company-page access, shared per-domain rate enforcement in a deployed transport and any search provider remain future integrations. Staff can register independently observed public facts through typed evidence intake. Contact proof establishes source publication, with mailbox delivery left unknown unless supplied as historical evidence.

The technical architect verified the official November 29, 2026 token-count billing statement. The catalog records a USD 0 fee for the supported Responses input-token operation, review through December 29, 2026 and the distinct revision `openai-count-free-2026-11-29-v1`. Default activation remains disabled. This phase used no provider invoice or real endpoint response. [OpenAI billing statement](https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens) · [Token-count certification](TOKEN_COUNT_CERTIFICATION.md)
