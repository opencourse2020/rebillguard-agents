# Local deployment

Follow the [README](../README.md) from the repository root. Build the migrate image once. The web, migration, watchdog and worker services share it. PostgreSQL and Redis must become healthy, and migrations must complete before workflow use. Seed only by an explicit demo command. Rebuild the image after changing source or the lock.

Use Python 3.13, the checked-in requirements.txt lock and the image digests in compose.yaml and Dockerfile. To refresh the lock intentionally, run `uv pip compile --python python3.13 --generate-hashes requirements.in -o requirements.txt` and review the resulting diff. A managed HTTPS proxy can supply its trust bundle to BuildKit with `docker build --secret id=ca,src=/etc/ssl/certs/ca-certificates.crt -t raos-p42:local .` before starting Compose.

The development web server and admin listen on host loopback port 8787. Use `docker compose exec app python manage.py createsuperuser` only for local inspection. Migrations and superuser creation are separate from demo data. PostgreSQL and Redis use private network names and named volumes. Running `docker compose down` keeps both volumes. The worker and watchdog use only the internal network. Migrations seed the global stop control. Creating the P3 demo explicitly initializes its isolated synthetic policy, budget and memory. General startup schedules no commercial work.

Use `docker compose up -d --wait` and check database, broker, dispatcher and reconciler readiness. For an independent acceptance stack, set a unique `COMPOSE_PROJECT_NAME` and loopback `RAOS_LOCAL_PORT`. Run the five smoke scripts in order on its disposable volumes.

```sh
python3 tests/compose_smoke.py
python3 tests/runtime_smoke.py
python3 tests/p3_smoke.py
python3 tests/p31_smoke.py
python3 tests/p41_smoke.py
python3 tests/p42_smoke.py
```

The P3.1 script creates a synthetic mandate and waits for two Celery tasks. Its result includes counts, decisions, settlements, denials and retained exposure. Check `real_counts` and `real_provider_requests` are both zero. Migrations `finance.0003` and `0004` retain existing P3 proposal links and establish append-only standing records. The P4.1 script exercises the full CRM batch, standing mock and watchdog lease recovery. The default `.env.example` runs offline. Standing activation requires a separate owner review of funds, policy, counting terms and deployment. [Operations runbook](OPERATIONS_RUNBOOK.md) · [Standing authorization](STANDING_AUTHORIZATION.md)

## P4.2 local communication services

Apply both communications migrations with the normal migrate service. The worker, watchdog and UI share the same locked image and database. The default configuration has no runtime grant files, active real mailbox, active commercial campaign or paid mail-processing route. The P4.2 example mailbox is inactive. Keep the two Gmail runtime credential files outside the build context. For the future separately reviewed owner procedure, see the [Gmail authorization guide](GMAIL_AUTHORIZATION_GUIDE.md).

The synthetic acceptance uses PostgreSQL, Redis and Celery. A full Compose down/up retains named volumes, the Gmail History cursor, imported CRM links, approvals, provider-side mock receipts and follow-up state. [P4.2 implementation report](P42_IMPLEMENTATION_REPORT.md)

## Isolated owner inference experiment

Build the reviewed Git archive with `ops/p43a build` and start the dedicated project with `ops/p43a up`. The wrapper checks the image ID of every RAOS service including the completed migration container. The private volumes, dedicated worker credential and loopback listener belong to the pilot project. [Environment, WSL2 provisioning and egress configuration](P43A_LOCAL_ACTIVATION_GUIDE.md)
