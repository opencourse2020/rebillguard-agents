# P1 replacement implementation report

Repository `opencourse2020/rebillguard-agents`, branch `p1/local-foundation`, targeting `main`. Base commit `99c2c0a3ef6d7637a55a5fa42f3184163cee34b4`. Clean-clone integration revision `178a8020b38aeb74fd95567ccafbeb4dedc0d536`. Final implementation commit `9e4203a3db794ccc2b5b8131d9145da5ea65fb5d` changes the CI format invocation to the locally verified cache-free command. The following commit adds this report only. To obtain its exact SHA from the branch, run `git log -1 --format=%H -- docs/P1_IMPLEMENTATION_REPORT.md`.

## Deliverables

The diff adds the Django project, scoped apps, one synthetic workflow, three initial migrations, demo management command, Compose stack, hash-locked dependencies, tests, GitHub Actions configuration and operator documentation. See `git diff --name-status 99c2c0a HEAD` for the file inventory. The migrations are `agents.0001_initial`, `core.0001_initial` and `orchestration.0001_initial`. The existing design document is the baseline.

PostgreSQL owns task identity and state. A task row lock and per-attempt token fence competing and expired workers. Enqueue and retry insert the internal outbox row in the state-change transaction. Publication and classification occur outside those transactions. Publisher leases permit duplicate sends after a crash. The P1 operator explicitly runs dispatch and recovery. This keeps the synthetic stack idle between experiments. Django's test runner exercises the same PostgreSQL backend as development. [Decision log](DECISION_LOG.md)

## Reproduction and fresh results

The clean clone used a separate Compose project, empty database and Redis volumes, the example environment and host port 8788. Docker reused verified base images and dependency layers. Python 3.13.18, Django 5.2.19, PostgreSQL 16.16, Redis server 7.4.12 and Celery 5.7.0 ran locally. Shell commands below assume a fresh directory.

```sh
git clone --branch p1/local-foundation https://github.com/opencourse2020/rebillguard-agents.git
cd rebillguard-agents
export COMPOSE_PROJECT_NAME=raos-p1-clean RAOS_LOCAL_PORT=8788
cp .env.example .env
docker compose build migrate
docker compose up -d --wait
curl -fsS http://127.0.0.1:8788/health/ready/
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --check --no-cache .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py migrate --check
docker compose exec -T app python manage.py test --settings=config.test_settings -v2
python3 tests/compose_smoke.py
```

Observed output included `{"database": true, "broker": true}`, `All checks passed!`, `System check identified no issues (0 silenced).`, `No changes detected` and `Ran 12 tests in 1.516s ... OK`. All 12 ran, with zero failures and zero skips. The separate smoke script uses a real prefork worker, the Redis broker and Compose lifecycle operations. To inspect another demo manually:

```sh
docker compose exec app python manage.py demo seed
docker compose exec app python manage.py demo enqueue --key manual-review --propose-email
docker compose exec app python manage.py demo dispatch
docker compose exec app python manage.py demo status --key manual-review
docker compose down
```

## Acceptance evidence

| Check | Result | Observed evidence |
|---|---|---|
| Clean clone, startup, health and migrations | PASS | Stack initialized with placeholders and fresh volumes. All three project migrations applied. Readiness reported both dependencies healthy. |
| Ruff, Django checks and schema drift | PASS | Lint, format, system check, drift and applied migration checks exited successfully. |
| Scoped idempotency and transactional work | PASS | Same-key enqueue returned the same UUID. Changing the payload returned a nonzero idempotency conflict. One initial event existed. |
| PostgreSQL claim, fencing and bounded retry | PASS | Two independent connections raced for the task. Exactly one claimed it. Expired and reassigned tokens failed finalization. A third transient failure terminated retries. |
| Real worker, duplicate publication and validated result | PASS | Clean-clone task `b65561aa-3458-46dc-aa32-453c7324889c` had three sent events, one transient run and one successful run. The audit contained one denial and one success. |
| Broker outage and recovery | PASS | With Redis stopped, dispatch exited with `broker_unavailable`. Task stayed queued and event pending. Restoring Redis and dispatching delivered the task. |
| Restart persistence | PASS | The smoke test recreated the stack with retained volumes and compared task UUID, state, attempts, runs, audit operations and outbox states with the pre-shutdown snapshot. |
| Fake-only policy and staff inspection | PASS | Tests rejected extra schema keys and unsafe runtime modes, exercised each forbidden action class, blocked socket construction during fake classification, checked safe error handling and denied admin edits. |
| P1 isolation | PASS | Work and pushes targeted the standalone repository's feature branch. No production data, accounts or paid services were used. |
| Open PR targeting main | FAIL | GitHub CLI PR creation returned HTTP 403 from the environment proxy for api.github.com. |
| Verify hosted CI | NOT_RUN | Actions lookup hit the same proxy denial. Hosted results are unknown. The workflow commands were exercised locally. |

Initial validation exposed unreadable image source files for the non-root process, an unpublished host port on an internal-only network, and Ruff attempting to cache in the root-owned app directory. The fixes set readable copy permissions, attach the web process to a port-publishing network, and run cache-free lint and format checks. The worker and data services retain the internal network. One extra validation invocation overlapped deliberate container shutdown and exited with `service "app" is not running`. The clean-clone checks ran sequentially.

## Security and limits

The demo accepts fixed synthetic evidence. The fake worker records typed classifications and proposed actions. Every external action is denied. Broker messages carry task UUIDs, audit events carry scoped identifiers and stable codes, and staff inspection hides inputs and leases. The checked-in environment example contains a disposable local database placeholder. Inspection found no tracked .env, private key file or live connector in the app and workflow packages.

The local database role can administer the disposable database. The audit service offers application-level append-only behavior. P1 has no production hardening or backup-restore certification. The dispatcher and stale lease recovery require operator invocation. Loss of a broker queue after publication can require explicit redelivery. [Operations runbook](OPERATIONS_RUNBOOK.md)

P2 remains pending. Its first tasks are a bounded provider interface, typed response evaluation against fake fixtures, and turn, time and usage limits. Any future live model smoke test requires separate authorization. P3–P7 remain pending.
