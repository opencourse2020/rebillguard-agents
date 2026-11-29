# Local tool registry

| Tool / version | Typed input | Typed output | Permitted roles |
|---|---|---|---|
| `prospect_evidence` / v1 | `fixture:ltl` | Verified fixture LTL flag | P2 prospect, executive |
| `qualification_score` / v1 | `fixture:ltl` | Integer from 0 to 100 | P2 prospect, executive |
| `quality_fixture` / v1 | `fixture:qa` | Independently labeled expected score | Quality reviewer, executive |

Each P2 fixture tool requires scope `synthetic-demo`, has effect class `local_read`, a one-second timeout and a 256-byte result ceiling. The registry contains the handler and Pydantic schemas. The gateway checks the role, inherited tool grants, evidence reference, scope, remaining allowance and deadline on every call. It validates the input, checks the result schema and enforces byte limits before returning data. The SDK function-tool wrapper uses the same gateway as the fake provider. The P1 prospect definition retains its empty tool list.

| P3 executive tool | Input | Result |
|---|---|---|
| `retrieve_memory` | Search terms and limit | Scoped revisions and provenance |
| `retrieve_verified_facts` | Search terms and limit | Verified facts with current sources |
| `retrieve_previous_decisions` | Search terms and limit | Reviewed decisions and outcomes |
| `retrieve_experiment_history` | Search terms and limit | Experiment records with kind and verification |
| `propose_memory_record` | Subject, category, kind, content and evidence IDs/digests | Acknowledgement of staging for fenced finalization |

The five tools obtain scope from the trusted executive context. Input length, result count and serialized result size are bounded. Only human operators can verify a claim, review a proposal, authorize money, activate policy or operate the switch. An email proposal produces a denied proposal and audit entry. The watchdog publishes a task UUID through the internal broker. [Memory design](MEMORY_DESIGN.md)
