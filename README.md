# RAOS local foundation

P1 runs one synthetic prospect review through a Celery worker. PostgreSQL holds the task, run history, audit and delivery state. The worker uses a deterministic fake adapter.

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

## Validate and stop

```sh
docker compose exec -T app ruff check --no-cache .
docker compose exec -T app ruff format --no-cache --check .
docker compose exec -T app python manage.py check
docker compose exec -T app python manage.py makemigrations --check --dry-run
docker compose exec -T app python manage.py test --settings=config.test_settings
python3 tests/compose_smoke.py
docker compose down
```

Run the smoke script in a disposable Compose project. It stops Redis and recreates the project containers to verify recovery. Named volumes retain state after shutdown.

See the [implementation report](docs/P1_IMPLEMENTATION_REPORT.md) for observed results and [project status](docs/PROJECT_STATUS.md) for scope.
