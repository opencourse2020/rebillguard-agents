# Persistent memory

Memory belongs to an operating scope. A `MemorySeries` identifies one subject by scope and key. Every `MemoryRecord` has its own UUID, monotonically increasing revision, content digest, author, creation and modification times, validity interval and sensitivity. Task and invocation IDs retain the origin of agent submissions. A reference from a later revision preserves the superseded record.

| Category | Example in a synthetic review |
|---|---|
| Episodic | Observation during an attempt |
| Organizational | Standing review convention |
| Knowledge | Source-backed LTL fixture fact |
| Decision | Approved decision with its recorded outcome |
| Experiment | Hypothesis and observed outcome |
| Procedure | Controlled procedure reference |

The typed content contains bounded text and an optional outcome. The separate claim kind distinguishes fact, observation, hypothesis, recommendation and approved decision. Verification records the reviewer's authority. An approved decision requires human review. A verified fact must also agree with each cited source's registered content.

## Write and review

`register_source(user, scope, label, content)` records an authorized source and canonical SHA-256 digest. The write service locks its sources, checks their scope, digests, validity and withdrawal, and serializes revisions on the subject row. Identical evidence and content in the same revision state return the existing record. An unverified claim may coexist with a verified revision. Replacing a verified record requires a reviewer, the previous verified revision ID and fresh provenance. `invalidate(user, obj)` withdraws a source or record while retaining its history.

The executive's proposal tool accepts only a typed claim and source references. The worker stages it in memory and validates its provenance again in fenced task finalization. The application derives scope, actor, task and invocation. A lost lease discards the staged write.

## Retrieval

The trusted execution context supplies the scope. The gateway checks the role, tool grants, inherited limits and deadline on every call. A query can return at most five synthetic-sensitivity records and a 3,600-byte JSON envelope. Relational predicates remove expired, future, superseded and invalidated records and reject invalidated or changed evidence. PostgreSQL text search uses the simple dictionary for bounded terms and searches text and outcomes. Results carry revision, kind, verification and source digests.

Memory text is untrusted model input. Stored claims cannot introduce tools, permissions, routes or approvals. The agent-facing surface admits synthetic-sensitivity content only. Reviewers can inspect provenance through the memory service. Operators with the general review permission have organization-wide review authority in this local deployment. [Tool registry](TOOL_REGISTRY.md)
