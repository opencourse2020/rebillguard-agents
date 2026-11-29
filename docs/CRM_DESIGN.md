# Prospect CRM

P4.1 records prospects for RebillGuard's evidence-backed LTL rebill review and dispute preparation. The first completed review is free and each subsequent review is USD 99. Initial validation has no subscription or guaranteed recovery. The original objective remains USD 12,000 collected revenue within the owner-confirmed original business period and the USD 1,000 original capital cap. The validation targets remain 100 qualified prospects contacted, five genuine submissions, three completed reviews and one paying customer.

| Records | Purpose |
|---|---|
| Prospect, Identifier, CandidateRecord | Scoped company identity, canonical domain, optional USDOT and docket, legal and trading aliases, geography and the original source rows. Empty identity fields and null scores mean unknown. Evidence-backed categories, size bands, authority and freight signals appear in the facts projection. |
| Source, Evidence, BusinessContact | Claim, structured value, verifier, provenance, observation and optional publication date, expiry, scope, observation digest and originating research task. Contact verification links one exact published address to a proof. Mailbox delivery starts unknown. |
| Assessment, Verification, StatusEvent | Deterministic policy, evidence IDs, components and blockers, independent verdict and lifecycle history. An eligibility read rechecks freshness, suppression and the verified assessment input digest. |
| ResearchBatch, BatchCandidate, ResearchTask | Approved objective and limits, original intake and phased jobs linked to the existing orchestration tasks. |
| HistoricalContact, Suppression | Prior communications, reported delivery and reply status, opt-outs and hard bounces. Missing historical date, message reference and reply remain unknown. |

The scopes `synthetic-prospecting` and `public-prospecting` have independent identity and suppression namespaces. No confidential data classification is accepted. A prospect is a commercial research record. Customer identity stays in RebillGuard.

## Identity and change control

Canonicalize domain casing, a leading `www.` and trailing dot. Normalize company names and aliases using Unicode NFKC, case folding and punctuation tokenization. Published contact addresses form weak match signals. A unique strong domain or regulatory match requires a corroborating company name or known alias and consistent IDs. Exact names and addresses alone produce review candidates. An ambiguous row preserves its input and potential matches and blocks existing prospects pending operator review. Staff can document a distinct-business resolution through the candidate admin action. Intake keys are stable within a source. A changed row with the same key requires a new source revision.

PostgreSQL unique constraints, transactional writes and one advisory lock per scope serialize imports, suppression, assessment and promotion. The batch transaction commits candidate links and outbox events together. Each work phase commits its writes and successor within the existing fenced task finalization. One failed company leaves other batch jobs available. Stored status is the last transition. Use the current-eligibility service for decisions involving freshness.

## Operator surfaces

Django Admin provides permissions for inspecting prospects, evidence, contacts, conflicts, assessments, batches and historical records. Operators with `crm.operate_research` may import and reassess. Independent reviewers with `crm.verify_prospect` attest to evidence, resolve checked identity conflicts and review operator assessments. `crm.manage_suppression` controls suppression. Historical import requires `crm.import_history`. Migrations create the schema and permissions. [Prospecting workflow](PROSPECTING_WORKFLOW.md) · [Qualification policy](PROSPECT_QUALIFICATION.md)
