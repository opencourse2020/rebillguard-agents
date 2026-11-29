# RAOS offline agent runtime

Run the P1 prospect fixture or the P2 executive, prospect and quality-review workflow through a Celery worker. PostgreSQL holds the task, run history, audit and delivery state. The P1 and P2 worker uses a deterministic fake adapter. P3 adds scoped memory, approvals, budgets and an automatically recovered executive workflow with an in-memory Responses provider. [P3 operator commands](docs/OPERATIONS_RUNBOOK.md)

## Start the stack

From this checkout, with Docker Compose v2 and an available loopback port 8787:

```sh
cp .env.example .env
docker compose build migrate
docker compose up -d --wait
curl -fsS http://127.0.0.1:8787/health/ready/
docker compose exec app python manage.py migrate --check
```

The one-shot migrate service applies migrations before the app and worker start. Copy the example on first setup only. All example values are disposable local settings. See [Deployment guide](docs/DEPLOYMENT_GUIDE.md).

## Run the fixture

```sh
docker compose exec app python manage.py demo seed
docker compose exec app python manage.py demo enqueue --propose-email
docker compose exec app python manage.py demo dispatch
docker compose exec app python manage.py demo status
```

Status reports the task UUID, attempts, runs, audit operations and outbox states. Repeat enqueue with identical flags to retrieve the original UUID. Omitting the flag with the same key yields `idempotency_conflict`. The proposed email records an `action_denied` audit event. Use a new key with `--transient-failures 1`, dispatch, then dispatch again after the retry becomes due. [Operations runbook](docs/OPERATIONS_RUNBOOK.md)

## Run the executive workflow

```sh
docker compose exec app python manage.py demo enqueue --role executive --key team-review --complexity routine --propose-email
docker compose exec app python manage.py demo dispatch
docker compose exec app python manage.py demo status --role executive --key team-review
```

The status includes the parent and child runs, hypothetical routes, actual model, prompt hashes, findings and usage. [Agent runtime](docs/AGENT_RUNTIME.md)

## Validate and stop

```sh
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --no-cache --check .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py test --settings=config.test_settings
python3 tests/compose_smoke.py
python3 tests/runtime_smoke.py
docker compose down
```

Run the smoke script in a disposable Compose project. It stops Redis and recreates the project containers to verify recovery. Named volumes retain state after shutdown.

See the [P2 implementation report](docs/P2_IMPLEMENTATION_REPORT.md) for observed results and [project status](docs/PROJECT_STATUS.md) for scope.
