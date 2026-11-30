# Outbound and historical reconciliation

## Execution journal

Every logical communication has a unique active identity, a stable RFC Message-ID, an exact-digest P3 proposal and a durable event trail. The journal reserves the scope and execution before dispatch. A committed dispatch marker consumes the approval. The provider checks the exact wire against the committed execution and records its single handoff before making the request. Application and transport retries cannot replay a started transmission.

| State or observation | Operator and watchdog behavior |
|---|---|
| Prepared | Inspect recipient, verified permission, purpose, sender, campaign, policy, subject, body, citations, expiration and independent QA. Edit by creating a replacement draft |
| Approved | An operator with release permission can start one attempt during the pilot window. Fresh suppression, mailbox identity, permission, eligibility, daily cap, policy and global switch must pass |
| Dispatch reserved | An abandoned reservation older than two minutes may return to approved. The old worker's reservation token becomes ineffective |
| Dispatch started | A crash, timeout or missing local receipt records uncertainty. The global switch can stop future handoffs |
| Uncertain, no positive Sent match | Keep the execution on hold. An empty, conflicting or unavailable search provides insufficient evidence for a retry. Later synchronization or operator reconciliation may supply a positive match |
| Provider accepted | Persist the provider message/thread IDs and the linked outbound message. Delivery remains unknown until independently evidenced |
| Confirmed rejection | A recognized direct Gmail invalid-argument rejection creates bounded evidence. A separate authorized reviewer, independent of proposer and approver, can confirm definitive failure. A replacement requires new QA and approval |
| Cancelled before handoff | A human may cancel an execution with confirmed non-dispatch. Revoked or rejected proposals cannot release |

Use the Outbound executions admin action to reconcile an uncertain send. It authenticates the authorized read mailbox and matches Sent using the RFC ID, sender, recipient, subject, expected thread and approved content digest. Reconciliation never invokes the send operation. Reserve, dispatch, provider acceptance, bounce evidence and recipient delivery remain distinct.

## Historical import

The mailbox is an evidence source for P4.1 HistoricalContact. In Django Admin open the mailbox's **Preview CRM history** link. The GET response contains at most 200 proposed event changes and a digest. It exposes the exact CRM target, date from the observation, message/thread IDs, reply or bounce evidence and current delivery knowledge. The preview performs no imports. A CSRF-protected POST to the same mailbox's `history-import/` endpoint must supply the preview digest as `digest`. Both operations require mailbox inspection and CRM history-import permission. Changed selections or evidence require a fresh preview. Repeating a committed import creates no duplicate. Inspect the next page after each commit.

Historical outbound mail supplies a sending date when observed. A previous send alone supplies no proof of delivery, reply or opportunity for follow-up. An unmatched delivery notice waits for its original message and exact affected recipient. An ambiguous company identity prevents a commit. Immediate suppression during authorized inbox synchronization is independent of this optional CRM import.

ProShip Logistics, Integrity Line Transportation, Boost Logistics, A2Z Freight Brokerage and CAL Logistics are candidate reconciliation hints supplied by the owner. Their names create no messages, dates, delivery outcomes, follow-ups or permissions. The P4.2 fixture uses only fictitious organizations.
