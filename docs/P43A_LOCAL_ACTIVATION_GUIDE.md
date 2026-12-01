# Controlled local inference deployment

The owner runs these steps on a dedicated local machine **after architectural review and separate Stage B authorization**. Starting the services creates no financial authority. Enqueuing an approved task can incur charges. The existing offline deployment continues to use `compose.yaml`.

## Prepare the reviewed build

On Windows 11 enable Docker Desktop's Linux engine and integration for your WSL2 distribution. Run the following in Bash inside that distribution. Use its Linux home filesystem for the checkout and credentials. Files under `/mnt/c`, shared Windows folders and synchronized directories can expose the file or change its mode. Use a Docker Compose v2 release supporting `create --no-build` and `up --wait`. Install git, python3, openssl and curl in the distribution. Use a dedicated Docker context with no production volumes, database credentials or external Docker networks attached.

```bash
git clone --branch agent/p43a-live-validation https://github.com/opencourse2020/rebillguard-agents.git
cd rebillguard-agents
git rev-parse HEAD
git status --porcelain
docker context show
docker compose version
ops/p43a build
```

If a managed package proxy requires a custom trusted CA, export `P43_BUILD_CA` as the path to the reviewed CA bundle before building. BuildKit mounts it only for the locked dependency installation.

Compare the full SHA with the architect-approved head before continuing. Expect an empty working tree. The build consumes the committed Git archive and labels the image with its revision. The wrapper compares the local image ID against the migrate, app, worker, watchdog and relay containers before starting them. A mismatch stops startup. Rebuild and recreate from the reviewed checkout with the pilot down. Replacing an image after enqueue fences the queued task at the worker.

## Protect the local secrets

Use a dedicated OpenAI project, a separate project credential and the narrowest permissions supported by the account for the two Responses operations. Confirm that the owner controls that project and can view its usage and invoices. Keep the provider credential outside the checkout and outside shell history. Disable terminal recording and shell tracing. Do the following once in the WSL2 Linux filesystem. Reuse the saved environment on later startups so PostgreSQL and Django keep their original secrets.

```bash
set +x
umask 077
pilot_dir="$HOME/.local/share/raos-p43a"
install -d -m 700 "$pilot_dir"
test ! -e "$pilot_dir/runtime.env" && (
  set -eC
  {
    printf 'export P43_DB_PASSWORD=%s\n' "$(openssl rand -hex 32)"
    printf 'export P43_DJANGO_KEY=%s\n' "$(openssl rand -hex 48)"
    printf 'export P43_OPENAI_FILE=%q\n' "$pilot_dir/raos_openai_key"
  } > "$pilot_dir/runtime.env"
)
source "$pilot_dir/runtime.env"
# read is a shell builtin. Input is hidden. No key is exported or passed to a subprocess.
( set -eC; IFS= read -rs -p 'Dedicated OpenAI project credential: ' pilot_input
  printf '\n' >&2
  test -n "$pilot_input"
  builtin printf '%s' "$pilot_input" > "$P43_OPENAI_FILE"
)
chmod 600 "$P43_OPENAI_FILE"
stat -c 'owner UID %u, mode %a' "$P43_OPENAI_FILE"
```

The container worker runs as UID 1000. The mounted regular file must be readable by that user and be owned by the worker or root, with no group or other permissions. If necessary, on a standard WSL2 Linux bind mount use `sudo chown 1000:1000 "$P43_OPENAI_FILE"` and `sudo chmod 600 "$P43_OPENAI_FILE"`. An engine with user namespace remapping may use a different host UID. Verify from inside the worker with `ops/p43a check-secret`. Stop if the check fails. Keep the file on a filesystem with working Unix ownership. Avoid debugging by displaying the key, environment, container configuration or secret file.

## Start and check

```bash
source "$HOME/.local/share/raos-p43a/runtime.env"
ops/p43a up
ops/p43a health
ops/p43a check-secret
ops/p43a owner
ops/p43a ui
```

Expect the migration service to exit zero, a healthy application, a Celery pong from `celery@pilot-worker` and “Protected file readable”. The owner command creates the dedicated local Django owner using a prompted password. Run it once. The UI command runs in the foreground and binds only host loopback. Leave it running in this terminal. In a second WSL2 terminal check `curl --fail http://127.0.0.1:8883/health/ready/`. The forwarder pins the verified app container ID and uses Docker exec to reach its private listener. Rootless engines can omit port publication for an internal-only bridge. This arrangement keeps the app private on those engines too. Press Ctrl-C in the UI terminal to close access. Use the same account to approve and enqueue. The admin is at `http://127.0.0.1:8883/admin/`. Never expose it on a LAN interface.

| Component | Effective configuration |
|---|---|
| Project | `raos-p43a`, named project volumes `pgdata` and `broker`, private database `raos_p43a`, `PGHOST=db`, `REDIS_URL=redis://redis:6379/0` |
| Common | `RAOS_PILOT=single-standing`, `RAOS_EXTERNAL_ACTIONS=disabled`, Gmail read and send disabled. The wrapper supplies `RAOS_BUILD_REVISION` and `RAOS_IMAGE_ID` |
| Worker | `RAOS_MODE=standing_authorized`, `RAOS_PROVIDER=openai_controlled`, `RAOS_MODEL_ROUTINE=gpt-6-luna`, `RAOS_EFFORT_ROUTINE=low`, `RAOS_COUNT_TARIFF_REVISION=openai-count-free-2026-11-29-v1` |
| Other application services | `RAOS_MODE=dry_run`, `RAOS_PROVIDER=fake`. Only the worker mounts `/run/secrets/raos_openai_key` |

The worker has only internal Docker networks. Its fixed transport uses a separate CONNECT relay for TLS to `api.openai.com:443`. The gateway permits only POST to `/v1/responses/input_tokens` and `/v1/responses`. TLS certificate checking stays enabled. The relay sees the destination hostname and port and carries encrypted traffic. It cannot inspect the request path. The relay itself has an uplink. Before a live experiment, the owner must enforce reviewed outbound DNS and destination restrictions for that uplink on the host, Docker Desktop VM, or an independently managed egress gateway. Verify actual firewall coverage for Docker Desktop / WSL2. Application path checks alone cannot isolate the host or a compromised relay. Build-time package and registry access is separate.

If account access, pricing evidence, project billing terms, firewall coverage or permission to spend is unclear, keep the pilot idle. Continue with the [owner smoke-test runbook](P43A_SMOKE_TEST_RUNBOOK.md).
