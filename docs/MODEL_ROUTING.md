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

The versioned table in `config/pricing.json` supplies Decimal USD rates per 1,000,000 tokens, effective 2026-11-29 for the design baseline. Input/output rates are 0.10/0.50 for Luna, 2/10 for Sol and 8/40 for Astra. These figures come from the supplied P2 package. The cloud proxy denied direct access to the official pricing page during implementation, so independent current-rate verification is outstanding. [Official pricing](https://developers.openai.com/api/docs/pricing)

The estimate uses uncached input times its input rate, cached input times its configured rate and total output times the output rate. Reasoning tokens are included in output. Missing token totals, missing cache breakdown or a missing rate for observed cached input produce an incomplete estimate. Unknown models and dates before the table's effective date yield an unknown estimate. Optional missing reasoning details can remain null when total output is known. Missing values propagate through usage aggregation. A fake run records zero tokens, zero provider requests and zero actual cost.

The table covers ordinary short-context text inference. It omits cache discounts until specified, cache writes, hosted tools, long-context tiers and service-tier adjustments. Estimates from mocked SDK responses are illustrative. They do not authorize spend or reconcile provider invoices.
