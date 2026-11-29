# Local tool registry

| Tool / version | Typed input | Typed output | Permitted roles |
|---|---|---|---|
| `prospect_evidence` / v1 | `fixture:ltl` | Verified fixture LTL flag | P2 prospect, executive |
| `qualification_score` / v1 | `fixture:ltl` | Integer from 0 to 100 | P2 prospect, executive |
| `quality_fixture` / v1 | `fixture:qa` | Independently labeled expected score | Quality reviewer, executive |

Each tool requires scope `synthetic-demo`, has effect class `local_read`, a one-second timeout and a 256-byte result ceiling. The registry contains the handler and Pydantic schemas. The gateway checks the role, inherited tool grants, evidence reference, scope, remaining allowance and deadline on every call. It validates the input, checks the result schema and enforces byte limits before returning data. The SDK function-tool wrapper uses the same gateway as the fake provider. The P1 prospect definition retains its empty tool list.

An email proposal from the synthetic review reaches the deny-only policy and creates an audit event. The dispatcher publishes one internal Celery message containing a task UUID. Enqueue, recovery and dispatch are operator commands. Agent output cannot invoke them.
