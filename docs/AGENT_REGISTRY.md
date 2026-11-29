# Synthetic agent registry

| Role | Definition / prompt version | Structured input and output | Default route | Grants |
|---|---|---|---|---|
| `demo_prospect_review` | 1 / `p1-v1` | P1 fixture → classification envelope | fake | Empty |
| `demo_prospect_review` | 2 / `p2-v1` | Fixture and complexity → classification and 0–100 score | routine | Prospect evidence, qualification score |
| `demo_quality_review` | 1 / `p2-v1` | Fixture and validated prospect finding → independent verdict | default | Quality fixture |
| `demo_executive` | 1 / `p2-v1` | Fixture and complexity → delegation plan, then consolidated finding | default | The three local tools and both child roles |
| `demo_executive` | 2 / `p3-v1` | P2 plan and consolidated finding with verified-memory retrieval | default | Three fixture tools, five scoped memory tools and the original two delegates |

The P3 demonstration explicitly seeds the governed executive. Its tree has an eight-turn cap. The P1 and P2 entry points retain their pinned definitions. The governed provider journals requests under application-generated invocation IDs before any tool follow-up or final output. [Financial governance](FINANCIAL_GOVERNANCE.md)

P1 seed creates the legacy prospect definition. Seed or enqueue with `--role executive` creates the three P2 definitions. Each registration fixes its input and output schemas, enabled status, allowed routes, grants and limits in Python. The worker resolves the stored role and prompt version and checks the stored configuration before use. An existing disabled or inconsistent record prevents execution. The seed command preserves existing records.

Instructions live in the versioned prompt registry. Each run records the role and definition version, prompt ID, version and SHA-256 of the exact UTF-8 instructions. Change the prompt version when editing instructions. Old P1 results preserve their original metadata. These agents accept a fixed synthetic company, LTL fixture or missing evidence, explicit complexity and demonstration flags. [Runtime](AGENT_RUNTIME.md)
## P4.1 roles

All four role definitions use version 1 and prompt version `p41-v1`. The `_synthetic` and `_public` suffixes bind the exact role key to the trusted scope. A phase must correspond to its approved research job. Synthetic roles use a local fake or a synthetic standing mandate with an in-memory transport. Public roles use local tools and already recorded evidence. The release disables governed public dispatch.

| Role key stem | Route | Responsibility |
|---|---|---|
| `market_intelligence` | Default | Bounded segment hypotheses, candidate statistics and scoped commercial memory |
| `prospecting` | Routine, default only for authorized complexity | Evidence gaps, duplicate signals and scoped research proposals |
| `prospect_qualification` | Routine | Interpret deterministic scoring and disclose blockers |
| `prospect_verification` | Default | Independently review provenance, freshness, duplicate status and suppression |

No commercial role can grant financial authority, modify the business objective, send an email or trigger a campaign. [Prospecting workflow](PROSPECTING_WORKFLOW.md)
