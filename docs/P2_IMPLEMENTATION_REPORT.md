# P2 implementation report

The feature branch is `agent/p2-runtime` in `opencourse2020/rebillguard-agents`. It starts at accepted P1 main commit `2d4c2c33989c55a0914b3c10a24d0b131e963a1f`. The final tested implementation is `874e5d1af7eaddc47ccbe765a1419f6beae8acbe`. The subsequent report commit identifies the review head. Resolve its full SHA with `git log -1 --format=%H -- docs/P2_IMPLEMENTATION_REPORT.md`. The implementation passed hosted CI. [GitHub Actions run 46259554228](https://github.com/opencourse2020/rebillguard-agents/actions/runs/46259554228)

## Changes

| Area | Files and behavior |
|---|---|
| Agent runtime | Added `apps/agents/{roles,prompts,routing,limits,tools,providers,openai_provider,runtime,accounting}.py`. The provider protocol carries typed input, expected output, model route, grants and bounded context. The runtime validates role-specific output and evidence. |
| Durable execution | Extended `apps/agents/models.py` and `apps/orchestration/{models,services,tasks}.py`. One task attempt owns a root run and linked child runs. A single token-fenced transaction commits outcomes, proposals, audit and estimates. |
| Migrations | `agents.0002_agentdefinition_definition_version` and `orchestration.0002_remove_agentrun_unique_attempt_and_more` add fields and replace the old per-attempt uniqueness constraint with root and child constraints. Historical usage, results and task identities are preserved. |
| Demo | Added `workflows/demo_executive.py` and extended the existing `demo` command with role, complexity and per-attempt inspection. The P1 command and original payload digest are supported. |
| Configuration | Updated `requirements.in`, its hash lock, `.env.example`, `compose.yaml` and `config/settings.py`. Added the versioned USD price table in `config/pricing.json`. |
| Tests and CI | Added `tests/test_runtime.py`, `tests/test_openai_provider.py`, `tests/test_runtime_database.py` and `tests/runtime_smoke.py`. The original P1 exception test patches the classifier at its new call site. CI retains the original checks and covers main, `agent/**`, the P1 branch and PRs targeting main. |
| Documentation | Updated the README, status, decisions, security policy, role and tool registries, deployment and operations guides. Added the runtime and routing guides and this report. |

The trusted executive graph runs prospect classification followed by independent QA. Each child inherits scope, evidence, deadline and remaining counters. The final synthesis must agree with both child findings. The role definitions and versioned instructions reside in code. Durable records hold prompt hashes, actual provider/model, projected route, exclusive usage and stable error codes. [Architecture and limits](AGENT_RUNTIME.md) · [Decisions](DECISION_LOG.md)

## Validation on 2026-11-29

A clean clone of the pushed implementation used fresh PostgreSQL and Redis volumes, a non-root worker and the example configuration. Python was 3.13.18. Installed versions were OpenAI Agents SDK 0.26.0, OpenAI Python 3.60.0, HTTPX2 2.16.2, Django 5.2.19, Celery 5.7.0, Pydantic 2.14.4, psycopg 3.3.9, Redis client 8.2.0 and Ruff 0.17.6. The services reported PostgreSQL 16.16 and Redis 7.4.12. SDK interfaces were checked against the official release documentation at commit `0ad2d63a9371a23333a95ea6878141a826c9cdda`. [Tagged SDK documentation](https://github.com/openai/openai-agents-python/tree/v0.26.0/docs)

```sh
export COMPOSE_PROJECT_NAME=raos-p2-acceptance RAOS_LOCAL_PORT=8791
cp .env.example .env
docker compose build migrate
docker compose up -d --wait
curl -fsS http://127.0.0.1:8791/health/ready/
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --no-cache --check .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py migrate --check
docker compose exec -T app python manage.py test --settings=config.test_settings -v2
python3 tests/compose_smoke.py
python3 tests/runtime_smoke.py
```

Readiness reported both dependencies healthy. Ruff lint and format passed. Django reported zero system-check issues, zero migration drift and all migrations applied. **36 tests passed, 0 failed, 0 skipped** in 3.721 seconds. Both standalone worker smoke scripts passed separately.

The P1 smoke stopped Redis, confirmed a pending outbox entry and restored delivery. Task `cbf08fd4-dbbe-482c-b9eb-1d1f60df76f8` completed after one transient failure and three publications, with one successful run. The full Compose recreation preserved the task, runs, audit and outbox.

The P2 smoke issued the equivalent of the following operator commands with a unique key:

```sh
docker compose exec app python manage.py demo enqueue --role executive --key team-review --complexity routine --propose-email
docker compose exec app python manage.py demo dispatch
docker compose exec app python manage.py demo status --role executive --key team-review
```

Observed task `faeb84d9-1f8c-43eb-8b7e-992b3cb19b92`, correlation `1e802ee6-2c24-4ee7-894d-8ac66fc5f083`, succeeded. The three linked roles selected `default`, `routine` and `default` and ran on `fake-local`. The result was `{"classification":"ltl_review","score":80,"verdict":"verified"}`. The attempt recorded four model turns, three tools, one denial, zero provider requests, zero tokens and USD 0.00 actual spend.

The mocked SDK test exercised a Responses function call and a second structured response with the validated tool result. A separate four-response SDK coordination test persisted per-role estimates totaling USD 0.000244 from fixture usage. An early test exposed the SDK wrapping an evidence denial in `UserError`. The adapter now preserves the stable local code. The regression test passed in the final suite.

## Acceptance criteria

| # | Criterion | Outcome and evidence |
|---:|---|---|
| 1 | Multiple registered roles | PASS. Three roles ran through the same runtime. The legacy prospect version still works. |
| 2 | Offline fake execution | PASS. Socket-blocked unit test and internal-network worker demo. |
| 3 | Mocked OpenAI adapter | PASS. Actual SDK Runner, Responses model, typed function callback, output parsing, refusal and request failure tests. |
| 4 | Deterministic model routing | PASS. Role, complexity, capability, effort and escalation tests. A substituted premium model terminates the mocked run. |
| 5 | Typed tool authorization | PASS. Role, scope, evidence, unknown tool, input and output validation, size and timeout checks. |
| 6 | Bounded observable delegation | PASS. Graph, cycle, depth, child count and permission tests. Two child IDs link to the fenced root. |
| 7 | Execution limits | PASS. Turn and time limits, shared tool allowance, maximum sizes and bounded retries exercised. |
| 8 | Outputs and evidence | PASS. Unknown fields, task mismatch, unsupported or missing citations, missing evidence and the final structured finding checked. |
| 9 | Usage and estimates | PASS against the configured rate table. Tests cover missing versus zero, cached input, included reasoning tokens and per-run aggregation. Independent verification of current rates is blocked. |
| 10 | P1 persistence and fencing | PASS. Actual schema upgrade preserved historical and queued P1 rows. Concurrent claims, stale reassignment, stale child writes and post-deadline finalization tested. |
| 11 | Regression and new suites | PASS. All 36 tests and both Compose smoke scripts completed. Hosted implementation CI succeeded. |
| 12 | Multi-agent demonstration | PASS. Persisted executive, prospect and QA results on the Redis/Celery worker. |
| 13 | No real external effects or spending | PASS. Fake-only startup, mock-only SDK transport and deny-only proposal policy. |
| 14 | Documentation | PASS. Operator commands, runtime and routing contracts, decisions and known limits are in the branch. |
| 15 | Open review PR | BLOCKED. The environment proxy returned HTTP 403 for the GitHub CLI GraphQL request to create the PR. The feature branch is pushed. |

## Outstanding items

The GitHub API grant is pending in the environment draft. The public Actions page supplied the hosted CI result. At report time the requested PR had no assigned URL. Its intended title is **P2: Bounded multi-agent runtime and OpenAI SDK integration**. [Open the PR comparison](https://github.com/opencourse2020/rebillguard-agents/compare/main...agent/p2-runtime?expand=1&title=P2%3A%20Bounded%20multi-agent%20runtime%20and%20OpenAI%20SDK%20integration)

The proxy also denied the official pricing pages. The effective-dated short-context table uses the supplied design rates. Cache discounts, hosted tools and long-context pricing are outside its coverage. The stored values are estimates. Persistent spending authority, uncertain-charge reconciliation and any live provider validation belong to a later package. [Pricing assumptions](MODEL_ROUTING.md)

A worker killed before fenced finalization can leave its in-memory child observations uncommitted. The durable root lease expires and existing recovery schedules a bounded retry. P2 uses fixed synthetic data and cooperative local tools. The worker has no path to live model execution.
