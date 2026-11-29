# Local deployment

Follow the [README](../README.md) from the repository root. Build the migrate image once. The web, migration and worker services share it. PostgreSQL and Redis must become healthy, and migrations must complete before workflow use. Seed only by an explicit demo command. Rebuild the image after changing source or the lock.

Use Python 3.13, the checked-in requirements.txt lock and the image digests in compose.yaml and Dockerfile. To refresh the lock intentionally, run `uv pip compile --python python3.13 --generate-hashes requirements.in -o requirements.txt` and review the resulting diff. A managed HTTPS proxy can supply its trust bundle to BuildKit with `docker build --secret id=ca,src=/etc/ssl/certs/ca-certificates.crt -t raos-p2:local .` before starting Compose.

The development web server and admin listen on host loopback port 8787. Use `docker compose exec app python manage.py createsuperuser` only for local inspection. Migrations and superuser creation are separate from demo data. PostgreSQL and Redis use private network names and named volumes. Running `docker compose down` keeps both volumes. P1 has no production deployment procedure.
