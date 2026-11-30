# Contact permission and Gmail channel policy

P4.1 outreach readiness describes research qualification. A published address, address verification, CRM score, campaign enrollment, human approval, model recommendation or legal footer cannot establish permission to use Gmail for a commercial purpose. P4.2 admits only a documented opt-in for the exact purpose or a specifically requested existing conversation. Unknown basis, identity or policy closes the channel.

| Evidence | Decision |
|---|---|
| Public role address, prior outreach list or no documented consent | Research or history reconciliation only |
| Documented, unexpired opt-in | Evaluate the exact mailbox, address, purpose, current policy, CRM evidence, prior exchanges, pending sends and campaign |
| Authorized customer inquiry | Require the exact contact, qualifying inbound message, thread-specific verified permission and truthful threaded response |
| Unsubscribe or positively correlated hard bounce | Apply the existing CRM suppression immediately across all commercial roles and campaigns in the same business scope |
| Ambiguous unsubscribe, unclear reply, disinterest or soft bounce | Pause commercial communications for operator review. Clearing a review revokes earlier consent and requires fresh documented permission |
| Unknown size or large enterprise | Unknown size remains a research candidate for acquisition. A verified large company needs a separately approved enterprise campaign and the enterprise permission |
| Uncertain or incomplete evidence | Retain the observation and deny dispatch |

An operator with `communications.verify_permission` records a basis, bounded evidence reference, exact address, purpose, expiry and thread when applicable. A new verification supersedes earlier grants for the same mailbox, contact, purpose and thread. `policy.revoke` withdraws a grant. Scope-wide suppressions take effect independently of any grant. For a conservatively held classification, `inbox.review_pause` takes an explicit decision, authorized reviewer and independent evidence reference. A model cannot lift a hold, approve a campaign or grant authority.

Channel policies are mailbox-specific, versioned, expiring and human-approved. The operator attests to verified legal identity and postal address, monitored unsubscribe handling, and permitted purposes. Commercial copy uses truthful sender information, an approved disclosure and visible mailto/reply opt-out. Changes to material policy, copy, evidence, recipient or consent invalidate release. The pilot has a scope-wide daily ceiling with no alternate-recipient escalation, tracking pixels or limit evasion.

## Official material and verification status

The design applies a conservative opt-in and purpose rule to Gmail use. Before any activation the owner must independently review applicability and the current text of each policy. Direct retrieval of all five pages returned HTTP 403 in the implementation environment. A complete legal compliance determination and provider approval remain external dependencies.

- Google Gmail program policies and abuse rules. [Gmail policies](https://support.google.com/mail/answer/16734397)
- Workspace acceptable use, including restrictions on unsolicited communications. [Acceptable Use Policy](https://workspace.google.com/terms/use_policy/)
- Data access, disclosure, use, security and transfer requirements. [Workspace API user data developer policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy)
- Sender identity, authentication, unsubscribe handling and provider requirements. [Email sender guidelines](https://support.google.com/mail/answer/81126)
- Truthful identification and subjects, valid physical address, clear opt-out and timely honoring of requests. These statutory obligations do not grant provider authorization. [FTC CAN-SPAM guide](https://www.ftc.gov/business-guidance/resources/can-spam-act-compliance-guide-business)
