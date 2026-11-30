# Communication design

P4.2 manages correspondence for the original RebillGuard offer. Small US freight brokers and 3PLs can request LTL rebill review and evidence-backed dispute preparation. The first completed review is free and each subsequent completed review costs USD 99. There is no initial subscription or guaranteed recovery. The original USD 12,000 collected-revenue objective and USD 1,000 original capital limit retain their original meaning. P4.2 establishes no new business period, balance, revenue or spending authority.

## Records and ownership

| Records | Durable relationship |
|---|---|
| MailboxConnection, MailboxSyncCursor | A dedicated mailbox, independently authorized read and send capabilities, one commercial Gmail label, an explicit set of CRM contacts and a resumable checkpoint |
| CommunicationThread, CommunicationMessage | A mailbox-scoped provider ID identifies each thread or message. The thread links to one BusinessContact and thereby to one Prospect. Each message carries a UUID, RFC ID when available, sender, recipient, direction, timestamp, provenance, subject, bounded text, purpose, campaign, correlation and delivery state |
| ContactPermission, ChannelPolicy | An operator attests to a particular address, purpose, evidence basis, expiry and conversation when required. The highest policy revision for the mailbox governs release. Fingerprints protect the reviewed configuration |
| Campaign, CampaignEnrollment, SequenceDefinition, SequenceStep, CommercialExperiment | An approved objective, target, cap and sequence are distinct from a recipient's authority. Experiments retain a hypothesis, metric and stop condition |
| MessageDraft, MessageReview, ActionProposal, OutboundExecution, DeliveryEvent | Draft, immutable approval binding, application QA, dispatch marker, provider observation and delivery evidence have separate records |
| ReplyClassification, PendingDeliveryReport, HistoricalContact, Suppression | Deterministic inbox findings, delivery reports awaiting a known original message, evidence-backed P4.1 history and scope-wide suppressions |
| CommunicationJob, FollowUpTask | Versioned synthetic role jobs use the existing transactional outbox and fenced task finalization. Follow-ups point to the prior accepted execution, sequence step, due date, draft and eventual execution |

Communication metadata and text stay in the restricted mailbox tables. Historical import copies the approved commercial event fields into the authoritative CRM history. The underlying P4.1 company, evidence and address retain their original identities. Policy and release services share the PostgreSQL advisory lock used by CRM identity and suppression writes.

## Agent boundary

Sales and Customer Success propose plain-text copy from the approved offer. Where current CRM evidence explicitly verifies LTL service, Sales can include one supported service claim and cite its evidence UUID. An inferred customer problem, price change, unsupported personalization or extra recipient fails release. Inbox Intelligence can recommend handling of synthetic classifications. Explicit opt-outs and correlated hard bounces take effect in application code during ingestion. Communication QA reviews the draft separately. Campaign Manager returns a bounded proposal for human review.

The only model-facing communication tool reads a bounded synthetic context. A trusted job determines the prospect, purpose, evidence, authorized history, model route and data class. Private mail has no eligible model workflow. Synthetic model jobs use the existing fake provider or the existing counted mock Responses gateway under a synthetic financial mandate.

## Metrics

The mailbox metrics endpoint counts current eligible prospects and verified-permission prospects by distinct CRM prospect. Eligibility requires an actionable purpose and current policy, permission, history, qualification and synchronization. Window and daily-cap checks run again at dispatch. Enrollments and drafts count records. Approved messages count executions that reached approval, including those later cancelled. Accepted, definitively failed and uncertain counts use the journal. A follow-up completes when its execution obtains a provider receipt.

Human replies count classified interest, information and pricing questions, review interest, objections, disinterest and opt-out responses. Automated responses, ambiguous messages, bounces and unrelated mail have separate classifications. Positive reply fraction divides positive messages by classified human replies. Answered-thread fraction divides distinct accepted threads with a later classified human reply by distinct accepted threads. Both return numerator, denominator and a null rate for an empty denominator. Provider acceptance, submission interest, actual case submissions and collected payments require different evidence. This package records no business submission or payment.

## Operational references

- [Contact permission and channel policy](CONTACT_PERMISSION_POLICY.md)
- [Gmail integration](GMAIL_INTEGRATION.md)
- [Campaign and follow-up workflow](CAMPAIGN_WORKFLOW.md)
- [Dispatch and historical reconciliation](OUTBOUND_RECONCILIATION.md)
