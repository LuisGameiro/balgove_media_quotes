# 05d — Operations

Developer guide for services and automation: `bootstrap`, Dagster, `dashboard`, `topics`, `version`
and `batch`. The offline run is in [05a — Basic run](05a-basic-run.md).

## Bootstrap

`bootstrap` applies `migrations/schema.sql` idempotently and syncs the source registry. For local
Postgres writes, set `PERSIST_TO_POSTGRES=true` in `.env` first:

```bash
docker compose up -d --wait postgres
uv run python -m media_quotes bootstrap
uv run python -m media_quotes run --date 2026-11-23
```

There is no migration chain and no downgrade migration; rollback is backup and restore. Legacy
`live_bing` rows are not rewritten by default. If a restored database still contains that provenance,
run `mq bootstrap --allow-legacy-retag` explicitly; without the flag the provenance constraint fails
closed. Set `POSTGRES_PASSWORD` before the first `docker compose up` because the named volumes keep
the credentials they were created with.

Bootstrap also provisions the current and next UTC `audit_events` partitions. Runtime audit writes
call the same idempotent provisioning function, so a long-lived process does not silently fall back
to the default partition after a month boundary. If older rows are already in `DEFAULT`, provisioning
moves them into a standalone monthly table and attaches it safely.

Runtime Postgres connections use the configured connect/statement timeouts and pool bounds.
Bootstrap DDL runs with the statement timeout disabled so large legacy partition conversions are
not interrupted. The retention report reads physical partitions from `pg_inherits` and reports any
rows still in `DEFAULT`.

The Dagster index-bloat check fails explicitly when it cannot measure bloat. To enable measurement
on a database role with extension privileges:

```sql
CREATE EXTENSION IF NOT EXISTS pgstattuple;
```

### Artifact writes and locking

`PERSIST_TO_POSTGRES=true` enables a PostgreSQL session advisory lock in
`src/media_quotes/db/locking.py`; offline runs are a no-op. The lock waits for the current holder,
so persistent runs cannot overwrite the same canonical artifacts concurrently. Multi-host
deployments also need a shared blob volume, and local backfill manifests remain single-writer rather
than a distributed queue. The legacy `MULTI_HOST` setting is currently unused. See
[06 — What is left](06-whats-left.md#production-operations).

### Backup and restore rehearsal

`scripts/ops/backup_restore_rehearsal.ps1` performs a real scratch rehearsal: it pg_dumps the
production `DATABASE_URL`, pg_restores into an **empty, distinct** scratch database, then runs
`mq bootstrap`, `mq doctor`, `mq maintenance restore-drill --from-db` and
`mq maintenance reverify --execute`. Safety guards refuse a scratch URL pointing at the production
host/port/database or reusing its database name, refuse a non-empty scratch database, and redact URLs
from logs. Native `pg_dump`/`pg_restore`/`psql` are required unless
`-PostgresClientImage postgres:16-alpine` is supplied. Production is read only by pg_dump. Legacy
`live_bing` retagging is destructive and stays explicit via `-AllowLegacyRetag`.

Operator evidence records a successful Postgres 16 rehearsal on 2026-11-28: 7 records repaired and 1
expected quarantine. `restore-drill` without `--from-db` only compares derived exports — it does
**not** restore a database. After a successful manual rehearsal, drop the scratch database; use
`-CleanupArtifacts` to remove its temporary production-copy artifacts as well.

The quarterly runner is `scripts/ops/quarterly_restore_rehearsal.py`. It selects the newest non-empty
canonical export with passing audit gates, creates a uniquely named scratch database, runs the
guarded rehearsal, drops only that generated database, cleans successful-run artifacts, and writes
secret-free evidence under `var/output/audit/restore-rehearsals/`.

Do not leave this task on a developer workstation. The local Windows task was intentionally removed;
production registration belongs to the production host owner.

### Production registration runbook

1. Use a dedicated service account with **Log on as a batch job** rights. Do not use a personal or
   administrator account.
2. Grant the database role only the rights needed to create and drop scratch databases. It does not
   need superuser.
3. Install the source checkout, project virtualenv, Docker or matching PostgreSQL 16 client tools,
   and a production `.env` with `DATABASE_URL` and the intended `OUTPUT_DIR` on the production host.
4. Register the task on that host with these settings:

| Setting | Value |
| --- | --- |
| Program | `<repo>\.venv\Scripts\python.exe` |
| Arguments | `"<repo>\scripts\ops\quarterly_restore_rehearsal.py"` |
| Start in | `<repo>` |
| Run as | Dedicated service account |
| Run whether user is logged on or not | Enabled |
| Highest privileges | Disabled |
| Trigger | 02:00 UTC on 01 Jan/Apr/Jul/Oct |
| If the task is already running | Do not start a new instance |

`schedule_restore_rehearsal.ps1` remains a convenience for an interactive Windows session; it does
not provision a production service-account principal. On Linux, use a systemd service for the same
Python command and a timer with `OnCalendar=*-01-01 02:00:00 UTC` plus the Apr/Jul/Oct equivalents.

Before accepting the schedule, run the command once as the service account. Confirm exit code 0,
a new evidence JSON under `var/output/audit/restore-rehearsals/`, no leftover `mq_restore_*` database,
and no temporary dump or scratch artifact directory. Record the task name, service-account owner,
next run and evidence path in the operations register. See
[05c — Governance](05c-governance.md#restore-drill).

### Dagster automation

Schedules and the review sensor always default to stopped in code. `ENABLE_*` variables no longer
change `default_status`. Dagster persists schedule/sensor state in `DAGSTER_HOME`; a schedule that was
explicitly started remains `RUNNING` across daemon restarts until it is explicitly stopped.

Check **Automation** in the UI before starting the daemon. Flags alone are not a safe way to prove
automation is off; only persisted state or the UI is authoritative.

When enabled, the daily and tiered schedules request `source_mode=live`; a manual asset run still
uses fixtures unless configured otherwise. The launcher scripts export `.env` values so Dagster's
Postgres instance config can read `DAGSTER_DATABASE_URL`. The full daily digest runs at **07:00 UTC**,
Tier 1 at 00/06/12/18 UTC, Tier 2 at **08:00 UTC**, and Tier 3 at **09:00 UTC**. The daily slots avoid
the Tier-1 hours, tiered runs use scoped artifact paths, and the collection concurrency limit
serializes live work. A pipeline ending in `status=failed` fails the asset instead of recording a
green materialization with `failed` in its metadata.

`archive_backfill_job` is the batched archive runner. It has **no schedule** and is launched only by
an operator. It walks the configured range in 5-day batches, each delegating to the same
`run_historical_backfill` service as `mq backfill`. The `work=archive_backfill` tag in
`var/dagster/dagster.yaml` limits it to one concurrent run, but only when Dagster uses the absolute
`DAGSTER_HOME` pointing at `var/dagster`. A bare `dagster asset materialize` without `DAGSTER_HOME`
runs on a throwaway instance with no limits. Execution requires `execute: true` and a positive
`max_cost`; see [05b — Collection](05b-collection.md#dagster-batch-backfill).

`daily_blob_prune_plan_schedule` runs at **04:30 UTC** and `weekly_blob_prune_execute_schedule` at
**Monday 05:00 UTC**. Both are **STOPPED by default** in code and are **not** started by
`enable_automation.ps1`; an operator must start them explicitly in the UI or CLI after reviewing the
manifest. Both read `<OUTPUT_DIR>/tombstones.json` (`<OUTPUT_DIR>` defaults to `var/output`).
Execution refuses an empty manifest, a missing Postgres reference verification, or a nonzero
maintenance exit. See [05c — Governance](05c-governance.md#blob-prune).

```powershell
uv sync --frozen --all-extras
.\scripts\ops\run_dagster.ps1
```

The Streamlit dashboard's Dagster tab reads the same instance state: active runs, automation status
and recent runs. Its controls stay disabled unless `DASHBOARD_ALLOW_DAGSTER_MUTATIONS=true` and the
Dagster webserver is reachable. Terminating a run or toggling automation requires typing the run id
or automation name; every action is appended to `<OUTPUT_DIR>/audit/dashboard-actions.jsonl`.
The tab never launches runs; live collection and backfills remain Dagster UI actions.

`run_dagster.ps1` sets an absolute `DAGSTER_HOME` and starts both the webserver and daemon.
`enable_automation.ps1` loads `.env` into the process before checking the `ENABLE_*` flags, so `.env`
values can replace exported process values. Set the desired flags in `.env` and confirm the
effective values with `mq dagster`:

```powershell
.\scripts\ops\enable_automation.ps1 -EnableSchedules -EnableSensor
```

The script still requires the explicit `-EnableSchedules` and/or `-EnableSensor` switches. It starts
only `daily_digest_schedule` and `review_queue_sla_sensor`; start tier and blob-prune schedules in
**Automation** or with the Dagster CLI. For a from-zero walkthrough, see
[05e — Dagster guide](05e-dagster-guide.md).

On an SLA breach the sensor logs at ERROR, writes `var/output/audit/sla-alerts.json` with the
overdue quote IDs, and includes that path in its Dagster skip reason. The alert is emitted only
when the overdue set changes; a steady breach is not re-alerted every tick.

### Shutdown order

To stop live acquisition safely:

1. terminate running Dagster runs from **Runs** or with the job's cancellation control
2. stop the schedules and the review SLA sensor in **Automation**
3. stop the `dagster-daemon` terminal last

Closing the Dagster browser UI does **not** stop the daemon. Do not restart the browser profile
while a browser-backed backfill is still running: the shared bundled-Chromium profile can be locked.
The Reuters route uses Playwright's bundled Chromium (no system Chrome channel), installed once with
`uv sync --frozen --all-extras --group render` followed by `uv run playwright install chromium`.

### Process lifecycle

There are two different execution models in the current checkout:

- **UI/daemon-managed:** materialize an asset from the Dagster UI. The daemon owns the run, and
  **Runs** provides logs, concurrency and termination.
- **In-process:** `mq ... --live` and `dagster asset materialize` execute in the calling process.
  They can outlive a closed terminal tab or a background-task cancellation that only affects the
  visible client.

To stop UI-managed work:

1. Terminate active or queued runs in **Runs**.
2. Stop schedules and the sensor in **Automation**.
3. Press Ctrl+C in the terminal running `dagster dev`.

Closing only the browser UI does not stop the daemon. Direct CLI jobs must be interrupted in the
terminal or task service that owns them. On Windows, this command helps identify project-related
processes without stopping them:

```powershell
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'media_quotes|dagster|reuters-browser' } |
  Select-Object ProcessId, ParentProcessId, Name, CreationDate, CommandLine |
  Format-List
```

Live collection is not yet Dagster-only. Direct CLI paths remain available and print soft Dagster
guidance; manual fetch/probe assets and cancellation support are implemented. A strict UI-only guard
was not approved. See [06 — What is left](06-whats-left.md).

## Compose daemon

`docker-compose.yml` runs a single `dagster-daemon` service — no webserver and no run worker are
started by Compose. The daemon is built from the root `Dockerfile`, sets `DAGSTER_HOME=/var/dagster`
and reads Postgres-backed instance storage through the required `DAGSTER_DATABASE_URL`. It mounts
`./var/dagster:/var/dagster` for instance state and `./var/output:/app/var/output` for shared
artifacts, and sets `PERSIST_TO_POSTGRES=true` plus the legacy `MULTI_HOST=true` value, which is
currently unused.

Run **one daemon per `DAGSTER_DATABASE_URL`**. Do not run a host `dagster dev` (which starts its own
webserver and daemon) against the same instance database as the Compose daemon: two schedulers would
double-fire automation and race the same runs. Use `dagster dev` for development or the Compose
daemon for a deployed instance, never both on one database. Set `POSTGRES_PASSWORD` in `.env`
before `docker compose up -d --wait`. The image entrypoint builds
`postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@postgres:5432/dagster` for its own service network
and percent-encodes reserved characters in the user and password. Host-run Dagster still uses
`DAGSTER_DATABASE_URL` from `.env`; percent-encode reserved characters in a host-written URL. A
deployment that uses an external Dagster database must override the service environment explicitly.
The init SQL creates `dagster` only on a new `pgdata` volume; create it manually when upgrading an
existing volume.

## Dashboard

Set `DASHBOARD_PASSWORD` and a separate `DASHBOARD_TOKEN_SECRET` in `.env` (or `st.secrets`),
then start the read-only Streamlit dashboard:

```bash
uv run streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1
```

The dashboard caches file reads and shows run metrics, digests, logs, coverage, review flags,
registry rows and a read-only quote browser. `mq dashboard` prints launch guidance.

Local HTTPS is configured in `docker/caddy/Caddyfile` for **`https://dashboard.localhost:8443`**,
with `https://localhost:8443` as a fallback alias. Caddy uses its internal CA and Docker publishes
port 8443 only on `127.0.0.1`; no public DNS, router forwarding or public certificate is required.
The running container is `mq-dashboard-caddy` with persistent CA storage in the
`mq-dashboard-caddy-data` volume. To restart it after Docker starts:

```powershell
docker run -d --name mq-dashboard-caddy --restart unless-stopped `
  -p 127.0.0.1:8443:8443 `
  --mount "type=bind,source=$PWD\docker\caddy\Caddyfile,target=/etc/caddy/Caddyfile,readonly" `
  -v mq-dashboard-caddy-data:/data caddy:2.10-alpine
```

The internal root is not publicly trusted. Windows may block automatic trust-store installation,
so Chrome/Edge can show a local certificate warning. The root can be copied from the container for
optional manual trust:

```powershell
docker cp mq-dashboard-caddy:/data/caddy/pki/authorities/local/root.crt .\mq-dashboard-caddy-root.crt
```

## Topics

`topics` lists, scaffolds or shows topic packs. `--action` is `list`, `init` or `show`; `init` uses
`--topic` for the new pack id plus `--name` and `--description`.

```bash
uv run python -m media_quotes topics --action list
```

`ACTIVE_TOPIC` selects the active pack; it defaults to `ukraine-war`.

## Version

`version` prints the version manifest.

```bash
uv run python -m media_quotes version
```

## Batch

`batch` is a cost-capped OpenRouter batch workflow. It plans by default; `--execute` submits a job,
`--status ID` checks it and `--apply` ingests the result. `--requests PATH` supplies the request file
and `--max-cost` is a flat local estimate ceiling, not a provider spend cap. A live key and Postgres
caching are required.

```bash
uv run python -m media_quotes batch --requests var/batch.jsonl --max-cost 50
uv run python -m media_quotes batch --status <job-id>
uv run python -m media_quotes batch --status <job-id> --requests var/batch.jsonl --execute --apply
```

Keep `LLM_PROVIDER=local` for deterministic, free summaries. Live inference needs a pinned
`LLM_MODEL_SNAPSHOT`, `OPENROUTER_API_KEY` and `PERSIST_TO_POSTGRES=true`; models can write section
summaries and optional translation, judge or obsolescence suggestions, but never choose quotes,
verify them or bypass the source gate. See
[05 — Command reference](05-command-reference.md#configuration).

## Next

See [05c — Governance](05c-governance.md) for retention and graph work.
