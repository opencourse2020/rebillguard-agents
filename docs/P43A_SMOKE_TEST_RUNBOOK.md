# Owner runbook for one synthetic standing task

Run in the reviewed local checkout after the deployment and health checks. Stage A uses mocked traffic. Only an owner with separate financial authorization may carry out the following live procedure. [Local deployment guide](P43A_LOCAL_ACTIVATION_GUIDE.md)

## Review the original finances

Use the original business records to establish the original period, USD 1,000 capital cap, actual expenses, actual collected revenue and actual remaining available capital. The USD 12,000 collected-revenue objective remains in force. Include outstanding obligations across other deployments when determining available funds. An isolated database has no visibility into other accounts or deployments. Never roll the period forward or assume a missing amount is zero.

```bash
source "$HOME/.local/share/raos-p43a/runtime.env"
read -rp 'Local Django owner username: ' owner
read -rp 'Original start (YYYY-MM-DD): ' start
read -rp 'Original end (YYYY-MM-DD): ' end
read -rp 'Actual expenses USD: ' expenses
read -rp 'Actual collected revenue USD: ' revenue
read -rp 'Actual remaining available capital USD: ' remaining
read -rp 'Approved allocation USD, positive and at most 0.25: ' allocation
facts=(--user "$owner" --period-start "$start" --period-end "$end"
      --capital-cap 1000 --expenses "$expenses" --revenue "$revenue"
      --remaining "$remaining" --allocation "$allocation")
ops/p43a pilot review "${facts[@]}"
```

Expect a proposal and no financial writes. Review the numbers against the evidence, including the current UTC date within the original period. Review the current OpenAI short-context text rates, model, reasoning support and free count tariff. The committed price and tariff revisions expire after December 29, 2026 UTC. A date edit is insufficient for renewal. Obtain fresh independent evidence and architectural review for changed rates, contract or model. Account-specific availability is unknown until the separately authorized experiment. [Pricing](https://developers.openai.com/api/docs/pricing) · [Counting terms](https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens)

## Activate, check and enqueue

```bash
ops/p43a pilot activate "${facts[@]}"
read -rp 'Mandate UUID printed by activation: ' mandate
auth=(--user "$owner" --mandate "$mandate")
ops/p43a pilot preflight "${auth[@]}"
ops/p43a pilot enqueue "${auth[@]}"
ops/p43a pilot report "${auth[@]}"
```

Activation prompts for the local owner password and `AUTHORIZE ONE TASK`. It atomically confirms the original objective, authorizes the allocation, activates a standing policy and creates its mandate. Expiry is the earlier of 24 hours or end of the original period. A second allocation in this pilot database is denied. No individual smoke approval is issued. The preflight uses local credentials, PostgreSQL and stored worker and dispatcher heartbeats. It makes zero OpenAI calls. Expect “Preflight passed” for `gpt-6-luna / low`. Any failed check stops release.

Enqueue is the point at which a charge can become possible. It creates one durable task for the fixed synthetic standing workflow. The same mandate always returns the same task UUID. The worker repeats release checks, counts the exact request projection, persists evidence with margin, reserves a ceiling, commits a dispatch marker, then issues a Responses request. A local qualification tool may lead to one more counted request. The limit across the task is two inference requests, 512 output tokens per request, with no premium fallback or automatic renewal. Terminal success, failure and expired-worker-lease recovery close the mandate.

## Interpret and retain evidence

Repeat `ops/p43a pilot report "${auth[@]}"` until the task terminates. Then run:

```bash
ops/p43a evidence "${auth[@]}"
```

This writes `p43a-evidence.md` in the checkout, excluded from Git. Preserve it in the owner's protected records. The report includes IDs, image, revision, dispatch counts, certified bounds, model, usage, estimates, commitments and billing state. “Passed” requires a validated durable output. A dispatch marker is the upper count of possible network handoffs. A lost response can leave the actual received count unknown. Preserve that ambiguity. A provider usage estimate remains pending independent reconciliation until matched to external billing. Compare project usage and invoice evidence with the response IDs, UTC window and token details. Use the existing finance reconciliation process for each independently verified charge. [Financial governance](FINANCIAL_GOVERNANCE.md)

## Stop and shut down

```bash
ops/p43a pilot stop --user "$owner"
ops/p43a pilot revoke "${auth[@]}"
ops/p43a pilot report "${auth[@]}"
ops/p43a down
```

Close the foreground UI with Ctrl-C in its terminal. The switch fences subsequent gateway dispatches. A request already handed to the provider may settle later. Inspect the evidence before shutdown. If a worker dies with a dispatched commitment, the watchdog marks the exposure uncertain after its grace interval. Keep the volume and use the same database for reconciliation. A changed model, lost response, invalid output, unsupported pricing, exhausted ceiling or missing authority ends the experiment. Retain holds and do not submit a replacement. Disable the project credential at the provider after the experiment. Shutdown retains the database and broker volumes. If the interface or owner authentication is unavailable during an incident, use `ops/p43a down` immediately and revoke the project credential independently.
