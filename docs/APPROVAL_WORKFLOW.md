# Operating policies and approvals

A policy revision is identified by its scope, synthetic flag, name and version. It contains an effective instant, allow and deny lists, required approvals and an action ceiling. A staff operator with `governance.activate_policy` creates a draft with `draft` and selects it with `activate`. The application hashes its identity, rules and effective time. PostgreSQL prevents ordinary updates and deletes of activated revisions. Activation advances the locked scope pointer and records the human actor. An unknown action, invalid revision, missing authority or explicit deny fails closed.

A proposal binds the task, optional run, scope, synthetic flag, action, validated payload, policy revision, proposer, reason, evidence, expiry and canonical digest. A scoped idempotency key prevents duplicate proposals. Agents can propose through their structured output. Reviewers authenticate through Django staff accounts and require the review permission. The service rejects self-approval.

| Operator decision | Effect |
|---|---|
| Approve | Bind the current policy ID and reviewed digest |
| Reject | Close a pending proposal with the reviewer identity and timestamp |
| Revoke | Withdraw an unused approved proposal |
| Execute a synthetic record | Revalidate the switch, digest, current policy and expiry, consume once and write a synthetic execution row |

Select proposals in Django Admin and use its **Approve**, **Reject** and **Revoke** actions after inspecting their payload and provenance. Grant operational staff view permissions for inspection. The internal endpoint accepts a CSRF-protected staff POST at `/ops/proposals/<uuid>/<approve|reject|revoke|execute>/`. Competing consumers serialize on the proposal and a one-to-one execution record. A changed payload or expired or superseded policy requires a fresh review.

A `provider.simulate` approval is a bounded synthetic task allocation. Each mock wire call debits its shared grant. A future `provider.responses` approval binds one exact wire digest and is consumed during pre-dispatch. A commercial email, payment, purchase, arbitrary HTTP request, shell command or customer access remains hard denied. The sole business execution handler records an internal synthetic action.

A staff member with `governance.operate_switch` can call `switch(user, True)` to stop new execution. The global row is initialized open with zero financial authority. Reopening requires the same permission. The switch and the final dispatch check serialize. A request already marked and handed to transport can still complete or incur cost. [Financial governance](FINANCIAL_GOVERNANCE.md)
