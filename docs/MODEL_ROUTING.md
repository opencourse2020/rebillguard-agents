# Model routing and estimates

| Alias | Default model | Reasoning | P2 use |
|---|---|---|---|
| fake | fake-local | none | Actual local execution |
| routine | gpt-6-luna | low | Routine P2 prospect classification |
| default | gpt-6.2-sol | medium | Coordination, quality review and higher-complexity classification |
| escalation | gpt-6.2-astra | high | Gated until spending authorization exists |

The role supplies its allowed aliases and default. Explicit standard or complex input moves a routine prospect task to the default route. Tool-using roles require function support. The executive requires coordination capability and enough remaining configured turns for planning, both children and synthesis. An unsupported model, effort, capability or mode fails closed. The escalation tier is unavailable even when requested explicitly or assigned to another alias. A provider failure never promotes the route.

Set `RAOS_MODEL_ROUTINE`, `RAOS_MODEL_DEFAULT` or `RAOS_MODEL_ESCALATION` to configure the aliases. Corresponding `RAOS_EFFORT_*` values must match the capability catalog. Each AgentRun records the selected alias, concrete hypothetical model, effort and reason alongside the actual provider and observed model. The workflow always executes locally. [Agent registry](AGENT_REGISTRY.md)

## Short-context estimates

The technical architect independently verified these standard short-context rates on November 29, 2026, as recorded in the P3 package. `config/pricing.json` stores the rates as decimal strings per million tokens. The local live-authorization review window ends December 29, 2026.

| Model | Input USD | Cached input USD | Output USD |
|---|---:|---:|---:|
| GPT-6 Luna | 0.10 | 0.01 | 0.50 |
| GPT-6.2 Sol | 2.00 | 0.10 | 10.00 |
| GPT-6.2 Astra | 8.00 | 0.40 | 40.00 |

[Official pricing](https://developers.openai.com/api/docs/pricing) · [Luna](https://developers.openai.com/api/docs/models/gpt-6-luna) · [Sol](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra)

The estimate uses uncached input times its input rate, cached input times its configured rate and total output times the output rate. Reasoning tokens are included in output. Missing token totals, missing cache breakdown or a missing rate for observed cached input produce an incomplete estimate. Unknown models and dates before the table's effective date yield an unknown estimate. Optional missing reasoning details can remain null when total output is known. Missing values propagate through usage aggregation. A fake run records zero tokens, zero provider requests and zero actual cost.

The governed adapter enforces a local short-context ceiling of 16,384 total input and output tokens. For each synthetic request it prices the whole allowed input at the uncached rate and the explicit output maximum at the output rate. A future live quote additionally requires an independently certified input maximum for the full, exact wire body. Unsupported tools, tiers, cache writes, missing or stale rates close the gateway. An unexpected response tariff or context retains a hold for review. Actual billing requires a provider reconciliation reference. [Financial governance](FINANCIAL_GOVERNANCE.md)
