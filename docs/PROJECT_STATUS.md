# Project status

P1 was accepted and merged in PR #1 at `2d4c2c33989c55a0914b3c10a24d0b131e963a1f`. The owner confirmed independent review and successful hosted P1 CI.

P2 was accepted in PR #2 at `0e9e1c826d47af0fb3c662d8e1db4d51afafac72`. It extends the durable worker with an offline agent runtime, three synthetic roles, bounded delegation and a mocked Responses SDK integration. The executive demonstration records a parent and two child runs under one task attempt. Publication and validation evidence is in the [P2 implementation report](P2_IMPLEMENTATION_REPORT.md).

P3 was accepted in PR #3 at `c987e70a3ce187489b59fac748c853aa8389c9d6`. It adds verified scoped memory, versioned approvals, transactional budgets, per-request financial records and continuous outbox recovery. The local executive demonstration uses seven mock SDK requests. [P3 implementation report](P3_IMPLEMENTATION_REPORT.md)

P3.1 is open for architectural review in PR #4 on `agent/p31-standing-authorization`. A synthetic operator mandate covers multiple tasks. Every inference receives an independent decision and reservation. The individual smoke path retains its one-task USD 0.25 limit. Delivered real allocation and expenditure are USD 0. Live standing counting remains blocked on billing verification. Actual remaining capital, collected revenue, expenses and the original business period still require owner confirmation. P4–P7 remain pending. [P3.1 implementation report](P31_IMPLEMENTATION_REPORT.md) · [PR #4](https://github.com/opencourse2020/rebillguard-agents/pull/4)
