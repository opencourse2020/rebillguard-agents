# RAOS — Master system design and implementation specification

**Version:** 1.0 (design baseline)  
**Date:** 2026-11-29  
**Packages:** P0.2–P0.6  
**Status:** Proposed for implementation; not deployed or security-certified.

## 1. Scope and evidence

RAOS is an isolated operating system for RebillGuard, the freight rebill review business. The business objective is $12,000 collected gross revenue (net of refunds and excluding taxes collected for authorities) within the original 12-month project period, with an original $1,000 capital limit. The original pilot price is $0 for the first completed review and $99 for subsequent reviews. Neither actual remaining cash, actual revenue, nor the exact remaining deadline has been reconciled for this design. The owner must confirm these values before financial automation or live spending. Do not silently reset the original deadline. At $99, 122 paid reviews produce $12,078 before refunds and tax; this is a volume requirement, not a forecast.

Evidence baseline: `REBILLGUARD_TECHNICAL_AUDIT.md`, supplied by Codex, dated 2026-11-29. Audited repository `opencourse2020/rebillguard`, branch `work`, commit `873725ae0f177c2b6aef1af0520b060f49e00e26` (WhiteNoise PR #10). A GitHub connector read confirmed that the repository's `main` currently points to that same commit. Codex reported 17 tests passed in an earlier local onboarding run, not a new test run or production inspection. All code findings in this design are based on that audit unless independently noted. Existing live infrastructure and backup restore tests were previously owner-reported; do not infer current production health from them.

### Non-goals

- No replacement TMS, carrier portal or generic autonomous-business framework.
- No agent-generated entitlement to disputed charges without supporting evidence.
- No automatic carrier filing, legal representation or unapproved payment/refund.
- No production case access, customer-document upload to an LLM, outbound email or provider charge during P1.
- No 14 always-running workers. Roles are invoked only when a bounded workflow requires them.

## 2. Architectural decisions

| ID | Decision | Rationale |
|---|---|---|
| ADR-01 | Separate RAOS repository (`opencourse2020/rebillguard-agents`, proposed) and Django service | Isolate AI, commercial workflows and their failures from customer intake. |
| ADR-02 | RebillGuard remains authoritative for customers, cases, document access, approved reports, case decisions and billing entitlement | Avoid duplicated business truth and broad database permissions. |
| ADR-03 | RAOS owns prospects, campaigns, suppression, agent tasks, agent runs, approvals for RAOS actions, budget and experiments | Enables commercial automation independently of case integration. |
| ADR-04 | Use deterministic Python/Celery workflows; invoke OpenAI Agents SDK for bounded reasoning steps | Durable business state is not an LLM conversation. No recursive CEO delegation. |
| ADR-05 | PostgreSQL is durable system of record; Redis is a replaceable task broker/cache; database outbox is authoritative | Recover jobs even when broker publication fails. |
| ADR-06 | Start with structured relational retrieval; postpone pgvector until approved knowledge retrieval demonstrably needs it | Reduce initial complexity and prevent unrestricted cross-customer retrieval. |
| ADR-07 | Default deny external actions; all side effects use a separate policy gateway | Model prompts and agent guardrails alone are not authorization. |
| ADR-08 | Human approval for pilot report delivery and final decisions | Existing application promises human-reviewed decisions; QA agents do not replace accountable review. |
| ADR-09 | Develop locally with Docker Compose, PostgreSQL and Redis; deploy on isolated VPS only after acceptance gates | Existing application host is shared; avoid additional expenditure before validation. |
| ADR-10 | Preserve manual_review_required and existing deterministic engine; add explicit versioned evidence and calculations | Current engine detects signals and case-level amount delta, not liability or recoverability. |

## 3. System boundaries

```mermaid
flowchart TD
    Owner[Owner / reviewer] --> Admin[RAOS staff admin]
    Admin --> Policy[Deterministic policy and approval gateway]
    Scheduler[Celery Beat / events] --> Work[Durable workflow runner]
    Work --> Agents[Bounded agent invocations]
    Agents --> Tools[Typed tools / action proposals]
    Tools --> Policy
    Work --> State[(RAOS PostgreSQL)]
    Policy --> State
    State --> Outbox[Outbox dispatcher and reconciler]
    Outbox --> Gmail[Gmail API - authorized commercial channel]
    Outbox --> API[RebillGuard private API - later gate]
    API --> RG[(RebillGuard canonical case data)]
    API --> Rules[Versioned freight rules and evidence]
    API --> Review[Human report approval and delivery]
    Agents --> Models[OpenAI Responses API]
```

RAOS never receives RebillGuard PostgreSQL credentials, staff sessions, private filesystem mounts, or arbitrary shell tools. Use a dedicated private HTTPS listener and independently verified workload identity. Both network filtering and application-level authorization are required. Production secrets remain local to each service. Nothing on the RAOS VPS needs an unauthenticated public listener; payment webhooks, if implemented, belong at a separately hardened ingress owned by the billing system.

### Ownership matrix

| Data or action | Canonical owner |
|---|---|
| Original case / verified customer / consent / files / retention hold | RebillGuard |
| Document derivatives, validated evidence and approved report | RebillGuard, with RAOS transient processing only |
| Deterministic calculation, dispute decision, status | RebillGuard |
| Prospect/contact-source history, outbound commercial communication and suppression | RAOS |
| Transactional case communication and delivery record | RebillGuard; RAOS can propose text |
| First-free entitlement, prices, orders, payment processor webhooks, receipts | RebillGuard billing boundary or dedicated billing service; RAOS reads reconciled events |
| Agent runs, approvals, expenditure reservations, strategy and experiments | RAOS |
| External carrier submission | Human authorized; disabled in initial system |

One owner per fact. IDs are opaque at integration boundaries. A CRM prospect is not automatically a verified customer. No merging by unverified email or company alone.

## 4. Model and framework configuration

OpenAI's official model catalog checked 2026-11-29 lists `gpt-6.2-sol`, `gpt-6.2-astra`, and `gpt-6-luna`. Sol is the initial default; Luna is for evaluated routine classification; Astra is exceptional escalation. Verify exact account access with a small owner-approved smoke test only after P1. Use config aliases, never hardcode model IDs in agent classes. Standard short-context Sol is $2 input/$10 output per million tokens and Astra $8/$40; prices and reasoning-billing treatment must be versioned, rechecked before live use, and stored per run. See official sources in §15.

```yaml
models:
  routine: {id: gpt-6-luna, reasoning_effort: low}
  default: {id: gpt-6.2-sol, reasoning_effort: medium}
  escalation: {id: gpt-6.2-astra, reasoning_effort: high}
  fake: {id: fake-local}
```

Configuration examples are proposed, not tested API requests. Validate the chosen model/effort combinations and pricing with current provider documentation. No unbounded context or output. Escalation consumes a separate budget reservation, records a reason, and is limited to one escalation per logical task. Prefer deterministic code for calculations, deduplication, time windows, routing, money and access control. Agents SDK handles bounded agent runs and typed function tools; Celery owns scheduling and retries; PostgreSQL owns business transitions. Do not add a second general-purpose orchestrator in P1.

## 5. Agent registry and tool contracts (P0.3)

All agents produce typed, versioned JSON. Tool access is an allowlist enforced by service code. Agent context is scoped by run ID, task ID, allowed data scope, policy version and budget reservation, not by a free-form prompt. Model-generated IDs and URLs are untrusted until resolved. Agents may propose, never independently authorize, side effects. The initial activation set is A01, A04, A05, A07, A08 and A10, but P1 only implements a synthetic workflow and no live agent calls.

| ID / role | Inputs → output | Allowed tools / limits | Model | Activate |
|---|---|---|---|---|
| A01 Executive Orchestrator | Objective snapshot, KPI snapshot, open tasks → ranked task plan with rationale, risk, cost bound, success test | `get_objective`, `get_kpis`, `get_budget`, `propose_task`; no arbitrary agents or external actions | Sol; gated Astra | P2/P6 |
| A02 BI & Strategy | Verified metrics, experiments → hypothesis and next test | `read_metrics`, `read_experiments`, `propose_experiment`; no fabricated results | Sol | P6 |
| A03 Market Research | Defined niche, query budget → sourced findings | `search_public_web`, `fetch_public_source`, `propose_knowledge`; no credentialed scraping | Luna/Sol | P4+ |
| A04 Prospecting | ICP, approved sources → candidate leads, qualification evidence, source dates | `search_public_web`, `fetch_public_source`, `find_existing_prospect`, `propose_prospect`; no invented email | Luna/Sol | P4 |
| A05 Sales | Qualified prospect, thread state, offer → outreach draft or follow-up recommendation | `read_prospect`, `read_thread_summary`, `propose_message`; cannot send directly | Sol | P4 |
| A06 Content Marketing | Approved topics and references → content draft | `retrieve_approved_knowledge`, `propose_content`; no auto-publish initially | Sol | Later |
| A07 Document Intelligence | Assigned, consented case documents and extraction request → page-level field proposals with confidence and provenance | `get_assigned_document`, `extract_native_text`, `ocr_page`; no email or finance | Luna/Sol | P5 after case gate |
| A08 Freight Analyst | Case revision, validated fields, deterministic results, dated carrier rules → draft findings and missing evidence | `get_case`, `get_analysis_run`, `request_deterministic_calculation`, `retrieve_carrier_rule`, `propose_finding`; no authoritative writes | Sol | P5 |
| A09 Dispute Specialist | Approved source findings, supporting terms → draft response and evidence packet | `get_validated_evidence`, `propose_report`; no carrier submission | Sol; gated Astra | P5 |
| A10 QA | Independent source evidence, draft, deterministic checks → pass/fail/needs-review with blocking errors | `get_case_evidence`, `verify_citation`, `verify_math`, `propose_quality_review`; no final signoff | Sol; gated Astra | P5 |
| A11 Customer Success | Authorized customer/task, verified status, current thread → routine update or missing-document request | `get_case_summary`, `propose_transactional_message`; no raw docs by email | Luna/Sol | P5+ |
| A12 Retention & Growth | Aggregated repeat-usage and approved contact preferences → follow-up hypothesis | `get_eligible_customers`, `read_experiments`, `propose_offer_test`; no price change | Sol | Later |
| A13 Financial Controller | Verified processor events, actual expenses, cost ledger → reconciliation summary and alerts | `read_payment_events`, `read_costs`, `propose_reconciliation`; cannot transfer funds or record model-invented revenue | deterministic + Sol | P6 |
| A14 Compliance & Risk | Action proposal, policy, consent metadata → advisory risk findings | `read_policy`, `read_authorization`, `propose_risk_review`; cannot bypass gateway | Sol; gated Astra | P3/P6 |

### Shared output envelope

All structured agent outputs have `schema_version`, `task_id`, `status` (`ok`, `needs_evidence`, `blocked`, `failed`), `result`, `evidence_refs`, `uncertainties`, and `proposed_actions`. Forbid unknown keys and validate types, lengths, enumerations, numeric ranges and object scope. Server derives actor identity, timestamps, actual model, token usage and permissions. Confidence is an advisory model signal, not a measured probability unless calibrated. Never persist private chain-of-thought; retain short decision rationale and independently inspectable facts.

Example evidence reference:

```json
{"document_id":"opaque-id","sha256":"64-hex-digest","extraction_revision":"rev-id","page":2,"quote":"Exact source text","start_offset":120,"end_offset":137}
```

Validate page numbering, exact quote/span, source version and case membership in RebillGuard. OCR quotes refer to versioned OCR text, not an asserted exact match to the original image. Mark illegible data explicitly. Do not treat a keyword match or self-rated confidence as proof.

Example action proposal:

```json
{"action_type":"commercial_email.draft","target_id":"prospect-uuid","payload_schema_version":1,"payload":{"subject":"...","body":"..."},"evidence_refs":["prospect-evidence-uuid"],"reason":"qualified LTL broker","estimated_cost_usd":"0.00"}
```

The gateway computes a canonical payload digest and authorization scope; ignores model-supplied authority. Bind approval to that digest, target, scope, policy version and expiry. Any mutation invalidates approval. Recheck at execution. Separate proposal, approval and execution identities. No action may be executed only because an agent says it was approved.

## 6. Persistent state and memory (P0.4)

Use UUID primary keys for RAOS operational entities, UTC-aware timestamps, Decimal for money, explicit unique constraints, migrations, indexes and schema versions. Keep immutable facts separate from mutable status projections. All state transitions occur through services, not direct admin editing of protected states. Introduce only the P1 subset initially.

| Entity | Required conceptual fields / constraints | Package |
|---|---|---|
| BusinessObjective | target amount, currency, period start/end, capital cap, status, version; unknowns explicit | P1 |
| AgentDefinition | stable role key, enabled, prompt version, model alias, tool allowlist, limits; unique role/version | P1 |
| AgentTask | UUID, task type, scope, idempotency key, payload digest, state, priority, attempt count, deadline, lease token/expiry, correlation ID; unique logical task identity | P1 |
| AgentRun | task FK, attempt number, agent/version, model, timestamps, outcome, safe error code, usage counters, cost state; unique task/attempt | P1 |
| AuditEvent | actor type/id, operation, object type/id, correlation ID, timestamp, minimized metadata; append-only via app service, not claimed tamper-proof | P1 |
| OutboxEvent | event ID, topic, schema version, payload, correlation, due time, lease, attempts, state; unique event ID | P1 |
| BudgetLedger / BudgetReservation | period UTC, provider, Decimal amount, reserved/settled/released/unknown, run FK; unique reservation, transactional limits | P3 |
| ActionProposal / ApprovalRequest / ActionExecution | digest, target, type, actor, policy version, expiry, status, idempotency, external ref, delivery state | P3 |
| AgentMemory | scope, fact/hypothesis, source IDs, observed/verified/expiry time, trust, supersedes; no raw case text | P3 |
| KnowledgeDocument / KnowledgeChunk | source URL/authority, effective dates, version/hash, access scope, review and expiry | P3+/P5 |
| Prospect / ProspectEvidence | company/contact, normalized identifiers, evidence URLs/dates, ICP signals, verification status; duplicates reviewed | P4 |
| Campaign / Communication / Suppression | approved template/experiment, normalized contact, thread/provider IDs, send status, suppression scope/reason; unique send key and immutable event history | P4 |
| CaseLink / ReviewDraftRef | opaque canonical IDs, revision, run and draft refs; no raw files or extraction contents | P5 |
| RevenueEvent / ExpenseEvent | processor/source event ID, amounts, currency, status, event time; unique provider event ID; reconciled facts only | P6 |
| Experiment / MetricSnapshot | hypothesis, segment, variant, outcomes, denominators, period, source, uncertainty | P6 |

Memory layers: working context transient and scoped; episodic events and safe run metadata; semantic knowledge sourced, versioned and reviewed; procedures in Git; organizational facts in typed tables. A retrieval query always includes scope and access checks before ranking. No global vector index of customer documents. Only verified facts enter knowledge; hypotheses remain separate. Expiry and supersession are explicit. Retain prompt versions and reproducible inputs by safe reference, not sensitive copies.

### Task and outbox semantics

Task states: `queued -> running -> succeeded|failed|retry_wait|blocked|cancelled`; `retry_wait -> queued`. Terminal success is not editable. Use transaction + row lock for claim and finalization. Fencing/lease token prevents expired workers overwriting a new attempt. Use bounded retries (initial max 3 attempts), retry only transient known errors, deterministic backoff, stale lease recovery and operator-visible dead-letter/failed tasks. A task handler must not hold DB transaction across network calls. Celery delivery is at-least-once; duplicate messages must be harmless. A durable outbox row is created in the same transaction as enqueue/state change; a dispatcher publishes due rows and reconciles failures. Duplicate publication is expected. For external effects, uncertain provider outcomes enter `unknown` and require reconciliation rather than blind resend. P1 outbox is internal-only.

## 7. Workflows

### Commercial track (no RebillGuard case access required)

1. Reconcile the original outreach history from the authorized RebillGuard mailbox; import verified sends, replies, bounces, opt-outs and suppression. Never assume five original messages are the complete current history. No live reads until owner authorizes the OAuth integration; use synthetic fixture during development.
2. Qualify prospect by verified business identity, active US broker/3PL operations, explicit LTL offering, contact source and evidence of likely fit. Estimated employee counts remain estimates. No guessing email patterns or scraping restricted platforms.
3. Deduplicate company, normalized contact, active campaigns and suppression list. Generate a personalized draft based on verified evidence. Start in approval-required mode. Route all sends through one gateway and transactional outbox, never direct model Gmail access.
4. Prior to send, reconcile inbound replies and bounces, enforce recent synchronization, opt-outs, accurate sender, valid authorized postal address, commercial disclosure, frequency limits and time windows. Recheck before sending. Suppress opt-outs immediately; never retry hard bounces. If mailbox sync is stale, stop outreach. If provider accepted an email but acknowledgment was lost, reconcile via a deterministic Message-ID and provider thread history; no blind retry. Human resolves uncertain outcomes.
5. Import submissions only after approved linkage; never infer that an email delivery or reply is a customer payment. Evaluate by funnel denominators. Initial commercial gate: 100 qualified contacts, 5 genuine submissions, 3 completed analyses, 1 paying customer. Continue outreach as small evidence-led experiments. Do not guarantee conversions.

### Case track (blocked until access/data gate)

Intake -> committed event/assigned job -> native extraction and approved OCR -> validated field proposals -> deterministic engine + explicit line-item rules -> draft finding -> independent QA -> human signoff -> canonical approved report -> transactional delivery -> payment/billing reconciliation -> close/purge. Missing carrier rules, unreadable sources, incompatible amounts or missing documents produce `more_evidence`/review escalation, not invented conclusions. Pilot never autonomously files a carrier dispute. `AnalysisRun.completed` does not imply `Case.completed`, nor does it imply valid extraction. Original engine's `manual_review_required` remains authoritative.

Case workflow must distinguish `submitted`, `in_review`, `completed`, `closed` and decision `pending`, `disputable`, `appears_valid`, `more_evidence`, `out_of_scope`. Approval/delivery rules can use a separate ReviewDraft/ReviewApproval/Report lifecycle rather than forcing additional status choices onto legacy Case. Only guarded transition service changes canonical status. Revalidate current revision, retention and assignment before each read/write; stale result cannot finalize a case.

### Finance and executive track

Read actual provider reconciliation events and manual verified receipts. Calculate net collected revenue, refunds, fees, costs, gross contribution, actual remaining cash and cumulative progress separately. No charge without explicit customer authorization and canonical eligibility; do not count dispute recovery as RebillGuard revenue. Finance controls actual receipts, not model estimates. Daily CEO plan proposes bounded tasks using verified KPI snapshots; weekly BI evaluates hypotheses. Schedulers use explicit `America/Chicago` for US outreach and UTC for persisted timestamps. No always-on reasoning loop.

## 8. RebillGuard internal API contracts (P0.2/P0.3)

Namespace `/internal/v1`. Contracts are proposed; none exists at audited revision. Each endpoint authenticates service principal, checks scopes, checks active assignment, and resolves children within the case. Use a case-scoped service identity (short-lived signed token, validated issuer/audience/signature/expiry; explicit operation scopes) over private HTTPS. Do not expose existing broad staff download endpoint to agents. Select identity issuer and key rotation design during integration; do not issue bespoke permanent JWTs as a shortcut. Deny by default; uniform 404 for unauthorized or nonexistent objects where appropriate; audited sanitized 401/403 for invalid principal/scope; 409 for stale revision/conflicting idempotency. No filesystem paths, secrets or tracebacks.

| Method / path | Contract |
|---|---|
| GET `/cases?cursor=...` | bounded list of assigned case references/revisions/status, no contact fields by default |
| GET `/cases/{id}` | canonical metadata and decimal strings, permitted fields only |
| GET `/cases/{id}/documents` | IDs, checksums, type, availability, extraction status, scoped filename if needed |
| GET `/cases/{id}/documents/{doc}/content` | separate content grant, validate same case, purge/hold/access rules, bounded streaming and access audit; rehash when required |
| POST `/cases/{id}/analysis-runs` | idempotency key and expected revision, server-derived inputs/actor, durable asynchronous job, 202 plus status URL; identical retry same job; conflict 409 |
| GET `/cases/{id}/analysis-runs/{run}` | run state, input manifest/version, coverage, observations and manual review policy; safe error codes |
| POST `/cases/{id}/review-drafts` | source run, revision, draft findings/evidence; validate references, same-case membership, citation spans and math; draft only |
| POST `/cases/{id}/transitions` | restricted authorized reviewer command with expected revision, reason and approved review when needed; atomic prerequisites and audit |
| GET `/events?cursor=...` | optional minimized committed event feed; assigned scope; replay/dedup |

Event envelope: `event_id`, `event_type`, `schema_version`, `case_id`, `case_revision`, `occurred_at`, `correlation_id`. No contact details or raw content. Events may be delivered multiple times; consumers deduplicate, reauthorize, and fetch current state. Support safe cursor replay and reconciliation. Avoid two independently writable copies of the case state.

## 9. RebillGuard mandatory integration-hardening track (RG-H)

Do not wait for this track to start the commercial-only RAOS foundation, but it blocks any production case integration. Work in the existing `opencourse2020/rebillguard` repo, separate branch, reviewed PR; never modify production directly.

- RG-H1 identity/retention: define verified customer ownership; service principal/assignment with expiry and scope; minimize fields; audit access. Fix cross-case evidence checks and prevent unverified contact updates from granting history. Align derivative retention (extraction text, evidence excerpts, report content, OCR copies, backups, logs, provider copies) with approved policy, hold and open-dispute behavior. Coordinate purge versus reads/analysis; avoid race between eligibility and deletion; use recoverable file/database deletion state. Do not claim backup copies vanish instantly. Fix stale Redis path and Nginx socket-group instructions; validate actual deployment separately.
- RG-H2 execution: immutable input manifest (document IDs/checksums/extraction versions, case amounts and revision, engine version), durable run job, idempotency, concurrent claims, stale run recovery; preserve history without indefinite sensitive text. Fix stale difference calculation and restricted writes. Skip/flag purged files. Resource-limit parsing and OCR. Test with PostgreSQL/Redis and actual worker in staging.
- RG-H3 evidence/review: versioned page-level extraction/OCR input, canonical field provenance, line-item validation and decimal calculations, tariff source/effective date, same-case citations, draft/approval/report lifecycle, guarded case transitions, delivery and billing boundaries. Build representative labeled cases and failure cases; do not replace rules with LLM verdicts. Review public privacy/terms and disclose/authorize actual model/provider processing before content transfer.

## 10. Security, autonomy and retention (P0.5)

Modes: `observe`, `draft`, `approval_required`, `limited_execution`. P1 uses `dry_run` (synthetic only); later approval required until explicit owner changes policy. Agent cannot change its tool list, prompt version, permissions, budget, pricing or approval requirements. Separate worker identities and secrets; deny arbitrary SQL, shell, staff access and arbitrary outbound HTTP. Use explicit allowed connectors and validated network destinations; public-page fetch must protect against SSRF (resolve and reject private/link-local/metadata addresses, validate redirects, size/time caps). Treat external pages, email and PDFs as untrusted content, not instructions. Do not allow a document agent to call a send/pay tool. Disable sensitive-content tracing by default, use sanitized logs, short-lived credentials, no secrets in repo or tests.

Proposed policy defaults (not live authorization): daily LLM/API budget $2; monthly $40, total uncommitted original capital cap subject to actual ledger reconciliation; 8 agent turns, 3 total attempts, max 1 premium escalation, 2 worker concurrency; 10 new qualified commercial contacts/day and at most 2 follow-ups, at least 4 days apart, weekdays US Central. Owner must authorize live sending and verify valid postal address, sender identity and policy. Use exact Decimal money and reservation in transaction before provider call, including conservative bounded max token/tool spend. Settle actual billed usage; unknown charges retain reservation until reconciliation; fail closed when balance unknown. Provider dashboard alerts alone are not a hard cap.

Initial data disposition policy proposal: raw originals and approved sensitive derivatives remain within RebillGuard access/retention boundary. Apply existing 90-day upload-based eligible purge semantics only after owner/privacy review of all derivatives; holds and open disputes suspend eligible purge. RAOS stores opaque references and minimized operational metadata, not raw customer content in persistent memory, Celery payloads, logs or embeddings. Temporary content is encrypted where feasible, scoped to job, deleted on success/failure and bounded by TTL; purge events revoke future retrieval and invalidate derived caches. Define finite retention of reports and extracts before activation. Backup rotation/restore must respect deletion markers and holds. Provider retention and data-region terms must be explicitly reviewed; store=false is not equivalent to zero retention. Source material sent for AI processing only after permission and approved provider policy. Do not promise legal compliance from design alone.

Kill switches: global external-action disable; per-channel disable; per-agent disable; case access disable; pause scheduler; revoke credential. Policy enforcement must be rechecked at execution, including queued actions. No live outbound side effect on system startup.

## 11. Observability and deployment

Local: Python 3.13 if compatible with pinned dependencies, Django 5.2 LTS series, PostgreSQL 16, Redis, Celery, Docker Compose; dependency lock or reproducible pinned requirements. Separate web/admin (local only), worker, scheduler, and outbox dispatcher as appropriate; scheduler not enabled for live workflows by default. No public DB/Redis ports. Docker named volumes, health checks, explicit development/test configuration, fixture data. Use mock providers; tests must not need API key or network. Production: small dedicated VPS without GPU, private network/API, TLS, restricted firewall, backup encrypted to independent destination, restore test, secrets via protected local config. Review capacity and costs before purchase; no purchase in P1.

Logs: structured safe metadata with correlation/task/run IDs, result, latency, token counts, cost and error codes. Do not include prompts with documents, raw emails, full customer names or credentials. Readiness check validates DB and broker separately from liveness; production readiness is not just `/health/` returning OK. Alerts for stalled leases, failed tasks, stale mailbox sync, unexplained delivery outcomes, budget exhaustion, failed backups, and case SLA breach. Owner gets summary/approval queue; do not build custom dashboard first.

## 12. Evaluation and acceptance gates (P0.6)

| Gate | Minimum criteria |
|---|---|
| P1 local foundation | clean clone setup, PostgreSQL/Redis available, migration check, unit+integration tests; one synthetic workflow end-to-end with persisted task/run/audit/outbox; repeated enqueue same key returns same task, different payload conflicts; concurrent claim no double successful effect; stale lease fenced; restart/broker failure recovery; no external calls and no secrets required |
| P2 runtime | provider adapter and typed outputs; fake model deterministic, invalid output blocked; role/turn/time limits enforced; one owner-approved small model smoke test only when authorized; no sensitive tracing |
| P3 governance | denial tests for all unapproved action classes; approval digest/version/expiry binding; policy recheck, cost reservation concurrency and unknown-cost treatment; scoped memory retrieval and provenance; kill switch test |
| P4 commercial | reconcile old outreach and suppression; fake Gmail tests for bounces/replies/opt-outs/stale sync/uncertain delivery; no duplicate send on retry; draft-only pilot; owner-approved first live batch; no claim of delivery without evidence |
| RG-H/P5 case | negative cross-case access and evidence tests; scoped content permissions; immutable manifests, idempotency and purge race tests; synthetic freight fixtures with exact amounts, OCR gaps, missing tariffs, adversarial doc instructions; independent QA and human signoff; no unapproved provider transmission |
| P6 management | actual payment/expense source reconciliation; duplicate events don't double-count; KPI denominators and provenance; budget and revenue targets reflect real ledger |
| P7 production | staging load and security test, dependency audit, secret handling, backup + actual restore, incident/kill switch drills; explicit owner launch authorization and evidence of safe workflow |

Quality of freight findings: require 100% valid material citations and exact deterministic money math on release-gate fixtures, zero cross-case citations, no unsupported tariff/entitlement assertion, explicit handling of missing evidence. These are test criteria, not measured performance. Use synthetic and lawfully approved, redacted representative cases. Have a qualified human reviewer label expected conclusions. Model routing calibrated against errors and cost, not assumed percentages.

## 13. Sequencing and responsibilities

P0.1 accepted discovery; P0.2–P0.6 delivered here as design baseline. P1 foundation next, in separate repo. P2 runtime, P3 governance, P4 commercial. RG-H hardening can be done in parallel after P1; no case data integration until RG-H gates. P5 case workflow, P6 executive/finance, P7 deployment. A first usable commercial pilot is higher priority than all 14 roles or dashboard. Resume existing manual sales validation while development proceeds; automation cannot manufacture demand.

ChatGPT: specification, architecture decisions, prompts, acceptance criteria and review of Codex reports/diffs when access available. Codex: actual code, migrations, tests, reproducible setup, branch/PR, evidence report. Owner: creates/authorizes repo access, provides local secrets and OAuth when explicitly requested later, confirms financial/retention/consent decisions and production authorization. No claim that either assistant has independently deployed software or obtained account credentials.

## 14. Open decisions and blockers

- Confirm current revenue, payments, cash spent, outstanding cases, original deadline, and outreach history before setting executable business targets.
- Confirm actual legal operator, authorized postal address, email permission/policy and data-processing terms. Do not use a model to invent these facts.
- Confirm selected repo access and branch permissions; GitHub main commit was verified but production versions not rechecked.
- Decide data retention and hold treatment for every derivative and backup before case access; review privacy disclosures, customer authorization and third-party processing terms.
- Confirm billing provider eligibility and collection process; no payments exist in audited application.
- Verify model availability, SDK dependency compatibility, usage accounting and actual token/tool prices with owner-approved bounded smoke test later.
- No live customer information or external actions in P1. No VPS or paid tools required for foundation.

## 15. Sources and provenance

- Codex, `REBILLGUARD_TECHNICAL_AUDIT.md`, 2026-11-29, §§1–15 (user-supplied). Primary repository evidence per report; not independently rerun.
- GitHub, [audited commit on opencourse2020/rebillguard](https://github.com/opencourse2020/rebillguard/commit/873725ae0f177c2b6aef1af0520b060f49e00e26), connector verified main HEAD 2026-11-29.
- OpenAI, [API model catalog](https://developers.openai.com/api/docs/models), [pricing](https://developers.openai.com/api/docs/pricing), [GPT-6.2 Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol), [Agents SDK](https://openai.github.io/openai-agents-python/), [guardrails](https://openai.github.io/openai-agents-python/guardrails/), [testing](https://openai.github.io/openai-agents-python/testing/). Checked 2026-11-29. Model availability and prices can change.

All other architecture, limits, schedules, model assignments, sequencing and test gates are recommendations, not existing functionality or measured results.
