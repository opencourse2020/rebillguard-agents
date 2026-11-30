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
## P4.1 commercial tools

The worker checks the registered role version and allowlist, the current scoped task and attempt, and typed inputs and outputs. Each phase inherits a six-tool limit. Results are capped at 4 KiB and evidence lists at eight items.

| Tool | Scope and result |
|---|---|
| `search_imported_candidates` | Approved batch objective, market and bounded candidate statistics |
| `retrieve_commercial_memory` | Scoped, bounded notes from the P3 memory service |
| `get_prospect`, `get_prospect_evidence` | Current job's prospect and minimized claim evidence |
| `find_duplicate_candidates`, `check_suppression` | Conflict and suppression checks for the current prospect |
| `request_company_research` | Advisory admission for a company on the batch's approved seed or fixture list |
| `propose_business_claim`, `propose_contact` | Validate an observation or exact published address against evidence linked to the job |
| `calculate_qualification_score` | Deterministic components, priority and blockers |

The typed qualification response carries the model's assessment. Trusted finalization requires the exact score. The independent verification job recomputes the gates. [Qualification policy](PROSPECT_QUALIFICATION.md)

## P4.2 communication context

`communication_context` accepts an empty object. It resolves the assigned CommunicationJob from the runtime context and reads the bounded synthetic objective, hypothesis, current CRM facts, permission basis, conversation dates, approved product and pricing, intake, draft copy and scoped verified-memory count. It has a three-second timeout and an 8 KiB result cap. Only the five registered P4.2 roles in the synthetic communication scope can call it.

The model tool catalog exposes no mailbox discovery, sync, send, credential, approval, suppression-override or financial operation. The separately reviewed `communication.gmail_dispatch` P3 action binds one transmission to its exact payload and journal. The generic `commercial_email.send` action stays denied. [Communication design](COMMUNICATION_DESIGN.md)
