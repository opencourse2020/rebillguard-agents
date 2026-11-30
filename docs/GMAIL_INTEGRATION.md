# Gmail integration

## Providers

| Interface operation | Gmail v1 behavior |
|---|---|
| `identity("read")` | Read the authenticated profile and history watermark with `users.getProfile`. Compare the exact canonical account address to the owner-authorized mailbox |
| `identity("send")` | Refresh the independent send grant and verify the verified email for that access token using Google's userinfo endpoint. Send-only Gmail access cannot call the mailbox profile method |
| `initial(label, page)` | List up to 20 Gmail message IDs from the dedicated approved label. Retrieve bounded metadata, then check the exact sender and recipient against the approved CRM participant set |
| `changes(label, start, page)` | Read Gmail History message-add and label-add events. Resolve the current message/label membership. Deleted or out-of-scope messages contribute no new correspondence |
| `conversation(thread, label)` | Retrieve at most 20 authorized messages for a locally known thread linked to an approved contact |
| `prepare(wire)`, `send(wire)` | Serialize one plain-text RFC message to base64url. Bind the sender, recipient, body, subject, RFC ID, unsubscribe and threading fields to the release path. Perform one Gmail send call from the committed journal |
| `reconcile(wire)` | Search the authorized Sent mailbox by RFC Message-ID. Confirm a single matching sender, recipient, subject, expected thread and approved content digest |

The deterministic fake stores simulated provider receipts separately from application receipts. The Gmail SDK mock uses the official static discovery document, serializers and response parsing over an in-process transport. Its request log contains verbs and paths. The live adapter has separate explicit read/send gates, exact capabilities, dedicated runtime secrets, standard certificate verification and a fixed Gmail API origin. Its send transport disables redirects and request retries. Dependencies and hashes are in the root lockfile.

## Synchronization

1. Capture the authenticated mailbox watermark before the initial listing. Persist the selection digest, scan phase and watermark.
2. Fetch a bounded page. Recheck the mailbox selection and checkpoint under the CRM scope lock. Persist the complete page, suppression changes, heartbeat and next-page token atomically.
3. On completion of the initial scan, start history catch-up at the captured watermark. Mark the mailbox current only after catch-up completes. An HTTP 404 on the history listing restarts the same authorized bounded full scan.
4. A credential failure, quota response, temporary error, incomplete scan or heartbeat older than 30 minutes closes release eligibility. The operator can retry synchronization. Successful prior pages remain durable.

Messages with unrelated participants, multiple recipients or an unauthorized label are excluded. The adapter can retain up to 1,000 characters from small, individually authorized top-level plain-text messages. It never requests raw MIME or downloads attachment bodies. Unsupported multipart, oversized or incomplete human replies require conservative review. Recognizable delivery-status reports use bounded per-recipient headers and an original-message correlation. Unresolved reports wait for the original or remain unclassified. Private content is unavailable to model tools.

## Source review

The cloud proxy returned HTTP 403 for the linked Google guide pages during this implementation. The SDK request contract was checked against the pinned Google discovery document and Google's public Python send sample. The live account, OAuth grants, Workspace verification, Gmail labeling behavior and delivery are externally unverified. [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) · [Synchronization](https://developers.google.com/workspace/gmail/api/guides/sync) · [Sending](https://developers.google.com/workspace/gmail/api/guides/sending) · [Threads](https://developers.google.com/workspace/gmail/api/guides/threads) · [Google Python sample](https://github.com/googleworkspace/python-samples/blob/main/gmail/snippet/send%20mail/send_message.py)
