# Responses input-token certification

The installed `openai==3.60.0` contract exposes `AsyncOpenAI.responses.input_tokens.count` and a raw response wrapper. Its generated resource posts to `/responses/input_tokens`. The typed response has object discriminator `response.input_tokens` and an integer `input_tokens`. The adapter also saves the HTTP request ID when supplied. The published guide and reference were attempted from the cloud environment and returned HTTP 403. The installed contract establishes the method and its input/output types. Actual provider counts and account billing remain unvalidated. [Official token-counting guide](https://developers.openai.com/api/docs/guides/token-counting) · [Official endpoint reference](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count)

## Count-to-inference mapping

| Provider-bound fields | Handling |
|---|---|
| `model`, `instructions`, `input` | Forward the complete values, including all permitted previous messages, function calls and function results |
| `tools`, `tool_choice`, `parallel_tool_calls` | Forward the local function definitions, schemas and selectors, with parallel execution disabled |
| `text`, `reasoning` | Forward structured output format/schema and the permitted reasoning effort |
| `max_output_tokens` | Retain in the inference digest. Reserve the entire output ceiling at its undiscounted output rate. |
| `store`, `stream`, `service_tier`, `include` | Accept only stateless, nonstreaming, standard service with no extra inclusions. These delivery controls stay in the full inference digest. |
| Additional fields | Deny. The supported subset excludes server-side conversations, response references, hosted tools, media, extended caching and automatic truncation. |

The installed contract documents disabled truncation as the default. The application independently checks that certified input plus maximum output fits the supported short-context tariff. It rejects a projection if the actual JSON serialized by the counting SDK differs from the entire expected mapping. The inference gateway recomputes the canonical digest of the full final request at reservation and again at dispatch. Changing even an output ceiling invalidates the evidence.

## What the certificate covers

Before a count request can leave the gateway, PostgreSQL records the mandate, logical task, attempt, root and invocation, sequence, role/version, classification, model, full wire and projection digests, method/version, inference tariff and counting tariff. A random receipt authenticates the count result. Only its hash is stored. A failed or interrupted count continues to consume its count allowance. No automatic retry can issue another wire operation.

A successful count produces an append-only evidence row with the returned integer, optional provider reference, observation time, expiration and safety margin. The margin is the larger of 16 tokens and 10% of the count rounded upward. Evidence expires within 60 seconds of the count marker or earlier at mandate expiration. A request must satisfy both the mandate's input ceiling and the pricing context limit after adding the margin. The output maximum remains separately reserved. Bulk updates or substituting evidence from another task, model, method, sequence, price version or mandate fail closed.

The deterministic fake token counter tokenizes canonical fixture JSON using a local lexical rule. It runs behind the installed SDK's in-memory count endpoint. Its counts are labeled as simulation evidence. The real path only accepts evidence from the protected provider method. A byte count, fixture value or model-supplied estimate cannot certify real input.

## Billing and transport

The synthetic count tariff is zero. P4.1 records `openai-count-free-2026-11-29-v1`, a USD 0 tariff for the official Responses input-token endpoint with the supported standard text projection and no normal inference quota consumption. The technical architect verified the terms on November 29, 2026. This revision expires after December 29, 2026. The default `RAOS_COUNT_TARIFF_REVISION` is empty. Unknown, stale, unsupported or positive tariffs deny access before any live credential read or network call. [OpenAI billing statement](https://help.openai.com/en/articles/4936856-understanding-and-counting-tokens) A paid count would require its own conservative commitment, dispatch marker and reconciliation support before enabling it. A verified zero-fee tariff would also require documented applicability, effective dates and an owner-authorized deployment. A mandate cannot rewrite the tariff.

The counting adapter uses an inert SDK credential and intercepts its exact POST. A future authorized count would pass a preliminary authority check before reading the protected secret and a final check immediately before committing its marker. The gateway constructs a fixed-destination HTTPS request with redirects, proxy inheritance and retries disabled. It supplies its own headers. The same controls apply independently to the inference that follows. Neither the credential nor complete provider-bound content is retained in financial or count history.

Standard short-context inference reserves certified input at the uncached rate and the full output maximum at the output rate. USD commitments round up to the ledger precision. Usage outside the certified bound records an incident. Supported observed usage still settles its full estimated cost. An unsupported actual tariff or uncertain response keeps the hold for human reconciliation. Exact provider invoices, endpoint latency, live counting equivalence and externally confirmed pricing for a count remain untested. [Standing authorization](STANDING_AUTHORIZATION.md) · [Live activation prerequisites](LIVE_PROVIDER_ACTIVATION.md)
