# Bounded agent execution

A Celery delivery claims one PostgreSQL task with a UUID lease token. The worker validates the registered definitions, obtains the root run ID and executes the attempt outside database transactions. Application-managed delegation runs children sequentially inside that attempt. Only the final fenced transaction writes child runs, structured results, denial events and the task transition.

## Provider boundary

`AgentProvider.execute(request, context)` is asynchronous. The request carries the trusted role, definition version, versioned instructions, typed fixture, hypothetical model route, tool grants, output schema, execution limits and correlation ID. The context supplies the task ID, attempt, scope, authorized evidence, monotonic deadline, role path and remaining allowances. Providers receive only the application-selected fixture and previously validated findings as model inputs.

`AgentExecutionResult` returns a validated output or a stable failure, provider, reported model, status and typed usage including duration. The fake provider deterministically handles verified or missing fixture evidence, a proposed email, and up to three simulated transient failures. The OpenAI adapter uses the installed official SDK's `Agent`, `Runner.run`, `OpenAIResponsesModel`, `ModelSettings` and `FunctionTool`. It configures strict structured output, bounded output tokens, reasoning effort, an explicit turn limit, local context and stateless Responses requests. Its constructor requires an in-memory responder. The SDK integration test issues a function call, executes the registered tool and sends its validated result into the second Responses request. [SDK documentation at the pinned release](https://github.com/openai/openai-agents-python/tree/v0.26.0/docs)

## Coordination and permissions

The executive requests a typed plan. The application validates the exact prospect-then-QA sequence against the trusted graph. The prospect first obtains the fixture signal and score. QA compares the prospect finding with the independent quality fixture. The executive receives only validated child findings to synthesize. The runtime checks the final typed result against those findings. Each child receives the same task ID, attempt, scope, evidence set and correlation ID, its own subset of tools, the earlier deadline and the remaining ancestral allowances.

Cycles, unknown or disabled roles, unexpected edges and increases in permissions fail closed. Completion distinguishes verified output, missing evidence, policy block, invalid output, refusal, timeout, transient failure and permanent failure. Retryable transient failures use the existing durable outbox and backoff. Task retries create a new root attempt.

## Limits and recovery

| Resource | Demo default | Maximum configuration |
|---|---:|---:|
| Model turns | 6 | 8 |
| Tool invocations | 8 | 12 |
| Delegation depth | 2 | 2 |
| Delegated children | 3 | 3 |
| Serialized input bytes | 8192 | 16384 |
| Serialized output bytes | 4096 | 8192 |
| Output tokens per model request | 512 | 2048 |
| Execution seconds | 45 | 45 |
| Durable attempts | 3 | 3 |

Turns, tools and child reservations debit every ancestor before work begins. Reaching an earlier task deadline shortens the run. Mock provider requests allow at most 15 seconds and tools at most one second under the enclosing deadline. The worker soft and hard limits are 50 and 55 seconds. The task lease lasts 60 seconds from claim. The runtime checks elapsed time again before accepting results. P2 fixture tools run in memory. The P3 executive also has bounded PostgreSQL memory tools. The Celery hard limit bounds a stuck process.

Finalization locks the task and checks state, token and expiry before writing run history. A stale worker loses write authority over the entire tree. If the process dies before finalization, the claimed root remains observable and recovery records an expired attempt. Child telemetry still in process memory can be lost in that window. The P3 gateway persists each provider request and its financial transitions before fenced finalization. Each underlying SDK POST receives its own reservation. Parent, child and sequence identifiers survive a lost worker. Late transport receipts can settle usage after lease expiry. Only the current worker can publish findings, persist proposed memories or finish the task. [Financial governance](FINANCIAL_GOVERNANCE.md)

## Storage and accounting

Each attempt has one root AgentRun and at most one child per delegated role per parent. All rows reference the same AgentTask, which owns the correlation ID. Usage on each row covers its own model turns, tools, requests and provider time. The executive's planning and synthesis calls accumulate on the root. The status command adds each row once and displays the latest attempt's totals. Parent wall time includes the children. Its usage counters exclude child work.

The agents migration adds a default definition version. The orchestration migration extends AgentRun with a parent link, partial uniqueness constraints, execution status, route, prompt identity and hash, timing and Decimal estimates. Legacy rows keep their original usage and outcome. New historical fields stay unknown where evidence is unavailable. Reversal before delegated runs is supported. Once child rows exist, the old unique task/attempt constraint cannot represent them. Preserve the upgraded database or restore an appropriate backup for rollback.
