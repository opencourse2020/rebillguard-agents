# Future owner authorization

The P4.2 deployment runs offline. `adam@rebillguard.com` is the inactive expected-account example. The synthetic demonstration uses a different mailbox under `.invalid`. No OAuth authorization was performed.

## Before requesting a grant

The mailbox owner and Workspace administrator must confirm the dedicated account, permitted commercial purpose, data retention, access roles, provider terms, and any required app verification. The Gmail read-only scope is restricted. Review applicability of Google's verification, Limited Use, disclosure, retention, security-assessment and deletion requirements for the deployment and its data flows. Record the decision and evidence outside mailbox contents. Obtain independent privacy and provider review before any future model processing of email. [Workspace user data developer policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy) · [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)

Verify the legal sender and current postal address, the monitored unsubscribe mailbox and the approved commercial disclosure. Configure and test a dedicated Gmail label for the explicitly selected conversations, replies, new unsubscribe requests and delivery notices. Confirm the routing works for a new-thread unsubscribe. Restrict the RAOS participant list to verified CRM identities. Record the scope, contact-permission evidence, expiry and operator.

## Separate credentials

| Capability | Exact authorized scope set | Account verification |
|---|---|---|
| Read | `https://www.googleapis.com/auth/gmail.readonly` | Authenticated Gmail profile |
| Send | `https://www.googleapis.com/auth/gmail.send`, `openid`, `https://www.googleapis.com/auth/userinfo.email` | Verified email from the same access token |

Provision separate grants through an independently reviewed owner-consent process. Reject a broader, incremental combined or unreported scope set. The implementation expects Google authorized-user JSON mounted at `/run/secrets/raos-gmail-read.json` and `/run/secrets/raos-gmail-send.json`. Each file must be regular, readable by the runtime user, owned by that user or root, and inaccessible to group and others. The reader rejects symlinks. Protect the directory and secret-store audit path. Supply the configured OAuth client ID separately. The adapter uses Google's fixed refresh endpoint and validates the granted scopes on refresh.

For a separately authorized future deployment, the service boundary is `policy.authorize_mailbox` with an authenticated staff owner, the exact address, real CRM scope, `live_gmail` mode, approved label ID, contacts and independent capability flags. `RAOS_GMAIL_EXPECTED_MAILBOX` pins the expected address. `RAOS_GMAIL_OAUTH_CLIENT_ID` pins the OAuth client. The independent settings `RAOS_GMAIL_READ_ENABLED` and `RAOS_GMAIL_SEND_ENABLED` accept only the explicit value `owner-authorized`. The shipped Compose configuration provides no secret mount or live activation. Maintain a current channel policy, separate human approvals and the global stop control.

On revocation or wrong identity, synchronization stops and an outstanding proposal cannot dispatch. Revoke the capability and grant at the provider, invalidate dependent permissions and review pending executions before changing accounts. Keep refresh tokens, access tokens, grant contents, private message text and secret files out of Git, fixtures, tickets, logs, audit metadata and reports.
