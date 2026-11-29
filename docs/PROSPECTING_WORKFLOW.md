# Prospecting workflow

An operator approves a batch objective, target market and cap before intake. The market role reads the objective, known commercial statistics and scoped P3 memory, then proposes segments, queries, exclusions and limits for a future decision. A recommendation carries no authority to start a campaign.

The current batch independently creates one prospecting task per unambiguous prospect. The prospecting role reads CRM evidence, detects gaps and proposes bounded research. The trusted worker collects only the approved synthetic page evidence in the demo. An ordinary public-file batch uses local tools and evidence already recorded by an operator. A qualification job calculates the policy score and an independent verification job recomputes it, checks provenance and eligibility and records a verdict. Every phase uses the existing Celery task, lease, watchdog, retries and transactional outbox.

## Offline demonstration

```sh
docker compose up -d --wait
python3 tests/p41_smoke.py
```

The smoke script uses a new logical key and interrupts the worker after a research claim to test watchdog recovery. For manual use, run `docker compose exec app python manage.py demo_p41 start --key example` then `status --key example` with the same command. The program reports import, deduplication, research, priority, blocking, history, suppression, missing evidence, recovery and spend. The labeled dataset contains 21 fictitious candidates and uses `.invalid` domains and addresses.

## File and history intake

Use a trusted account with the relevant Django permission and a bounded operator-curated file. Share input files with the management command through your local Compose file mount or repository workspace according to the environment's data handling rules.

```sh
python manage.py crm_import csv candidates.csv --actor operator --scope public-prospecting --reference import:list-v1
python manage.py crm_import approved_seed seeds.csv --actor operator --scope public-prospecting --reference import:seed-v1 --batch area-one --objective "Review LTL fit" --market "US brokers"
python manage.py crm_import history prior.csv --actor operator --scope public-prospecting --reference import:prior-outreach-v1
```

Candidate CSV requires `key,legal_name` and accepts `trading_name,domain,country,region,city,usdot,docket,contact_hint,authority`. Seed lists require a canonical domain. Historical CSV accepts `company,domain,address,communicated_on,medium,external_reference,delivery,reply,opt_out,notes`. Dates use ISO format and fields can be blank. The engine imports only historical evidence and suppressions. A scope match uses a prospect, domain, published address or exact normalized company name. Ambiguous history conservatively prevents treating matches as new. An opt-out or hard bounce requires an address or domain. No inbox or delivery provider is consulted.

Staff can record verified observations using `crm_verify` with a prospect UUID, source category, source URL, typed claim and timezone-aware observation date. The command checks `crm.verify_prospect`. The Admin also supports independent assessment review and suppression.

Commercial memory uses `apps.crm.commercial_memory.remember` and the existing P3 source and revision services. Notes reference scoped evidence, assessment or batch UUIDs. Hypotheses remain unverified. A verified fact delegates to existing CRM evidence and inherits its expiry. A qualification memory represents a historical decision. The CRM controls current prospect eligibility. [CRM design](CRM_DESIGN.md) · [Research source policy](RESEARCH_SOURCE_POLICY.md)
