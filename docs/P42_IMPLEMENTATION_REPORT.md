# P4.2 implementation report

## Scope and publication

The base is the P4.1 merge on main, `33d441600b179543859341fc644e705628e706f8`. It contains the accepted P4.1 feature revision `ade81b8dac10762a58b9d49445293871e566ef4a`. The final executable implementation is `4f48632369860bdf230423dd6ffe3af06941d043` on `agent/p42-communication-gmail`. The subsequent evidence commit adds this report. Its exact branch-head check is available in the [branch Actions history](https://github.com/opencourse2020/rebillguard-agents/actions?query=branch%3Aagent%2Fp42-communication-gmail). The feature branch is published and has not been merged.

The requested review title is **P4.2: Governed communication intelligence and Gmail integration**. The environment proxy refused access to GitHub’s GraphQL endpoint with HTTP 403 during both normal and escalated PR creation attempts. The public repository showed no PR ref matching the feature head. The authorized fallback is the [review comparison against main](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent%2Fp42-communication-gmail?expand=1).

## Implemented

- Persistent, scope-locked campaign, consent, conversation, journal, classification, experiment, review and scheduling records reference existing CRM identities. Opt-outs and hard bounces immediately enter P4.1 suppression.
- Bounded Gmail History synchronization stores a watermark before scanning, persists pages atomically, resumes pagination, deduplicates events and recovers expired cursors. Historical CRM changes require an exact dry-run digest. Historical candidates from the owner's list have no fabricated contact events.
- Sales, Inbox Intelligence, Communication QA, Customer Success and Campaign Manager use versioned schemas, code-owned grants, scoped evidence and a read-only tool. The financial gateway admits only synthetic communication work. A real inquiry can use deterministic handling without ever becoming a public-research or live-inference input.
- Application QA and P3 proposals bind exact content, sender, recipient, thread, evidence, permission, origin, policy and expiry. Execution records distinguish reservation, committed start, provider handoff, acceptance, uncertainty and independently confirmed failure. The watchdog resumes safe pre-dispatch reservations and holds started sends. A missing Sent result cannot authorize another attempt.
- Pilot controls enforce a maximum of two follow-ups, four Chicago business days between steps, five started messages per business scope per local calendar day and a weekday sending window. Staff views expose sync, scoped history, reconciliation, metrics and emergency controls.
- Metrics count distinct eligible prospects, approved and accepted messages, bounces, human replies, review interest and follow-up completion. Each rate returns its denominator. There is no customer, revenue or delivery inference from a provider receipt.

## Mocked

The deterministic mailbox fake and the official Gmail v1 SDK over an in-process transport use synthetic addresses and state. A separate synthetic receipt table survives worker termination and full-stack recreation. The demo enrolls fictitious contacts with fixture permission evidence. Five commercial roles run through the real task outbox and Celery worker. A counted mock Responses request exercises the synthetic standing mandate and ledger. The demo's pilot-window clock is simulated.

## Disabled

Both Gmail capabilities are off by default. The inactive example address is `adam@rebillguard.com`. No real mailbox was connected. No OAuth flow, live synchronization, external send, attachment processing, private mail inference, paid model work, production case access or deployment ran. The offer, original USD 12,000 collected-revenue objective, original USD 1,000 capital limit and original business period retain their existing meaning.

## Externally unverified

Direct requests for the five official provider/legal policies and four Gmail guides received HTTP 403 from the environment's outbound proxy. The official Google Python sample was accessible and the pinned static discovery document supplied the tested API contract. Current policy applicability, Workspace restricted-scope verification, actual account/grant identity, legal sender/address, unsubscribe routing, real delivery behavior and customer outcomes require external evidence. Source links and the operator procedure are in the [permission policy](CONTACT_PERMISSION_POLICY.md) and [authorization guide](GMAIL_AUTHORIZATION_GUIDE.md).

## Files and migrations

The branch adds 32 files and modifies 25, including this report. Gmail uses the hash-locked google-api-python-client 2.202.0 and google-auth 2.63.1.

| Area | Files added or modified |
|---|---|
| New communication application | `apps/communications/` package initialization, `models.py`, `providers.py`, `gmail.py`, `sync.py`, `inbox.py`, `policy.py`, `outbound.py`, `scheduling.py`, `metrics.py`, `contracts.py`, `workflow.py`, `admin.py`, `fixtures.py`, `demo.py`, and `management/commands/demo_p42.py` with its package initializers |
| New PostgreSQL migrations | `communications.0001_initial` creates the new entities, foreign keys, scoped uniqueness and partial unique active transmission constraint. `0002_followuptask_next_check_at_and_more` adds review metadata and follow-up recheck time. No existing CRM identity, governance proposal or business record is backfilled with permission |
| Existing application integration | `apps/agents/{roles,tools,eligibility}.py`, `apps/crm/provider.py`, `apps/finance/services.py`, `apps/governance/{services,admin}.py`, `apps/orchestration/{services,tasks}.py`, and `apps/orchestration/management/commands/watchdog.py` |
| Deployment and dependency lock | `config/settings.py`, `compose.yaml`, `requirements.in`, `requirements.txt`, `.dockerignore`, `.gitignore`, and `.github/workflows/p1.yml` |
| Validation | `tests/test_p42.py`, `tests/test_p42_controls.py`, `tests/test_p42_crash.py`, and `tests/p42_smoke.py`. All 96 earlier tests and their five smoke scripts are preserved |
| New documentation | Communication design, Gmail integration, Gmail authorization guide, contact-permission policy, campaign workflow, outbound reconciliation and this report |
| Updated documentation | Project status, decision log, agent registry, tool registry, security policy, operations runbook, CRM design and deployment guide |

## Verification

### Code, database and worker checks

| Check | Observed result |
|---|---|
| Locked image, Ruff lint and formatting | Build succeeded. Ruff passed, and all 182 files selected by the formatter were already formatted |
| Django checks and migrations | System check reported zero issues. Both communications migrations applied in PostgreSQL. Migration drift check reported no changes. The pending-migration check exited zero |
| Exact implementation test suite | **134 tests passed in 221.244 seconds**, including all 96 earlier tests and 38 P4.2 tests. The suite used PostgreSQL and exercised concurrent workers on separate connections |
| New regression coverage | 3 OAuth tests, 8 sync/inbox tests, 13 release tests, 10 further policy/runtime tests, 3 real worker-termination tests and 1 P4.1 migration-compatibility test |
| Forced worker termination | Three subprocesses were killed with SIGKILL, after reservation, after the committed start marker, and after simulated remote acceptance before local receipt. Only the first could return to approved. The last recovered one positive receipt without a second provider handoff |
| Previous smoke scripts | All five passed locally on `7ba50ba`. P1 recovered from a broker outage in two attempts and retained its journal after recreation. P2 produced three role runs and score 80. P3 settled seven synthetic requests, retained one uncertain hold and republished lost work. P3.1 counted and settled four synthetic requests. P4.1 imported 21 candidates, completed 19 research jobs and settled 58 mock requests with zero failed jobs |
| Hosted Actions | The exact executable revision `4f48632` passed the CI workflow with Ruff, Django, all migrations, all 134 tests and all six smoke scripts. [GitHub Actions run 46391072659](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46391072659) |

The final code change correlated a deterministic delivery report to its original outbound message and exposed that negative delivery evidence in the CRM preview. Its regression checks cover a report arriving before its original message, the original RFC ID, the correct affected address, and both rows in the preview. The earlier smoke scripts themselves are unchanged.

### Synthetic communication demonstration

The full local worker and restart run on the final executable revision `4f48632` used 14 fictitious CRM businesses, 16 conversation threads, 18 messages and 13 reconciled history records. All six jobs completed across five roles, including separate QA jobs for the sales and customer replies. The web service, worker and watchdog all ran image `sha256:9ed07abc43521542050f90ca2763ad201bd27f64d63b9206388679de6a9da787` before and after full-stack recreation. Hosted CI independently passed the same smoke.

| Observation | Measured result |
|---|---|
| Identity, initial history scan, incremental change and expired cursor | Mock profile verified. Expired history recovered through the bounded full scan and catch-up. Final history cursor was 16 |
| Governance and release | 3 drafts approved, 3 provider receipts, 3 journal acceptances. Published-address-only permission was rejected |
| Recovery | 1 execution went through uncertainty and was reconciled against Sent. 0 remained uncertain. A reply cancelled 1 scheduled follow-up |
| Inbox | 1 hard bounce, 1 soft bounce, 1 explicit opt-out, 1 ambiguous opt-out, an out-of-office reply, an objection and a prompt-injection fixture held as ambiguous |
| Commercial metrics | 3 permission-verified prospects, 3 enrollments, 8 classified human replies, 2 positive replies, 2 information requests and 0 recorded review-interest messages. Positive reply fraction was 2/8. Answered accepted-thread fraction was 1/3 |
| Isolation and spending | 1 counted mock model request, 0 real model requests, 0 real Gmail API calls, 0 actual emails and USD 0.00 actual expenditure. The mock-only test also denied network sockets, live HTTP and grant-file access |
| Persistence | Full Compose down and up retained the mailbox ID, cursor, classifications, CRM history, accepted receipts, uncertainty event, cancelled follow-up and metrics. The pre/post report comparison passed |

A fresh preview on the final implementation proposed **five additional CRM changes** after the 13-row historical import. For the fictitious Tamarack Quay inquiry, the preview linked the mock response in thread `t1` to `operations@c1.5abb1f612a.example.invalid`, with synthetic observation date 2026-11-30, CRM sending status `sent` and reply `unknown`. This second preview was left uncommitted. The original outbound messages `m6` and `m7` carried correlated hard- and soft-bounce evidence. The prior historical send `m9` and the three mock acceptances retained unknown recipient delivery.

One exploratory run mixed a worker and web image from different revisions. The application returned `qa_or_binding_denied` before creating any outbound executions or provider receipts. The successful repeat started all services from the same verified image. Business evidence for a genuine submission, delivery or paying customer was unavailable and none was claimed.

Reproduce in an isolated Compose project with the checked-in dry-run settings. Run the repository CI commands and then the six scripts in order. The last script uses actual PostgreSQL, Redis and Celery, performs the Gmail SDK calls against its in-process transport and restarts the stack. [Workflow definition](../.github/workflows/p1.yml) · [Communication smoke](../tests/p42_smoke.py) · [Operations runbook](OPERATIONS_RUNBOOK.md)

## Acceptance criteria

| # | Criterion | Evidence and outcome |
|---|---|---|
| 1 | Durable communication and campaigns | PostgreSQL migrations, identity constraints, persisted demo and restart comparison |
| 2 | Mocked Gmail contract | Static SDK discovery, local HTTP serialization/parsing, pagination, thread headers, MIME, scope and Sent matching tests |
| 3 | Wrong mailbox rejected | Read profile and independently token-bound sender identity both fail closed |
| 4 | Idempotent synchronization | Initial paging, incremental history, duplicate input, persistence rollback, expired cursor and heartbeat tests |
| 5 | Safe historical CRM reconciliation | Preview digest, changed-preview denial, exact linkage, unknown delivery and repeated import checks |
| 6 | Independent contact permission | Unknown, published-only, expired, superseded, scope-mismatched and suppressed inputs cannot release; pilot segment gates are separate |
| 7 | Reply and bounce classification | Synthetic classified conversations and correlated per-recipient hard/soft delivery notices |
| 8 | Immediate opt-out propagation | Ingestion transaction writes CRM suppression before returning; ambiguous unsubscribe pauses and review requires fresh evidence |
| 9 | Evidence-backed Sales and independent QA | Worker-created draft and separate review job; missing, unrelated or expired CRM citations fail deterministic release |
| 10 | External-action authorization | Current owner policy, payload digest, separate human decision, expiry, revocation, switch, identity and daily-cap checks |
| 11 | Safe uncertain sends | Concurrent dispatch, single handoff, real SIGKILL at three boundaries, negative Sent search and positive late receipt |
| 12 | Follow-up cancellation and pause | Business-day arithmetic, cap of two, stale sync, fresh permission, thread preservation and reply cancellation |
| 13 | Measured outcomes | Explicit numerators and denominators; acceptance, delivery, review interest and revenue remain separate |
| 14 | All regression and new tests | Passed, 134 tests on PostgreSQL including all 96 baseline tests. |
| 15 | Complete offline demonstration | Passed, 16 threads, 3 synthetic transmissions, 1 recovered uncertainty and matching state after stack recreation. |
| 16 | Hosted CI | Passed for the executable revision. [Actions result](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46391072659) |
| 17 | Zero live activity and expenditure | Mock provider isolation, offline socket-denial test, zero real mailbox/model requests, zero actual emails, USD 0.00 actual spend |
| 18 | Documentation and review | Seven requested documents and eight project-guide updates are available. The environment proxy blocked GitHub API access with HTTP 403. The requested [comparison fallback](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent%2Fp42-communication-gmail?expand=1) is available. |

## Limits

The preferred plain-text path is deliberately bounded. Complex or incomplete MIME, uncertain DSN formats and ambiguous responses remain subject to human review. The pilot uses Chicago weekdays and does not model federal holidays. A policy change, an empty Sent search or a missed cursor cannot establish non-dispatch. Actual provider acceptance and real customer outcomes have not been tested. This phase leaves acquisition inactive and stops before P4.3.
