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

### Multi-host writes

`MULTI_HOST=true` opts into distributed safety: it requires `PERSIST_TO_POSTGRES=true` and a shared
blob volume mounted on every host. Artifact writes then take a PostgreSQL session advisory lock from
`src/media_quotes/db/locking.py`, so two hosts cannot overwrite the same canonical artifacts; local
backfill manifests remain single-writer and are not a distributed queue. The default `false` is a
no-op for offline and single-host runs. See [06 — What is left](06-whats-left.md#production-operations).

### Backup and restore rehearsal

`scripts/ops/backup_restore_rehearsal.ps1` performs a real scratch rehearsal: it pg_dumps the
production `DATABASE_URL`, pg_restores into an **empty, distinct** scratch database, then runs
`mq bootstrap`, `mq doctor`, `mq maintenance restore-drill --from-db --reference ...` and
`mq maintenance reverify --execute` against isolated scratch artifacts and URLs. The drill reads
records back from the restored Postgres database and compares their IDs and content hashes with the
untouched reference; it never compares two copies of the same export. Safety guards refuse a scratch
URL pointing at the production database or reusing its database name, refuse a non-empty scratch
database, and redact URLs from logs. Native `pg_dump`/`pg_restore`/`psql` are required unless
`-PostgresClientImage postgres:16-alpine` is supplied. Legacy `live_bing` retagging stays explicit via
`-AllowLegacyRetag`. Production is read only by pg_dump.

The 2026-11-28 Postgres 16 rehearsal passed: the database-backed drill matched the 2026-11-27
reference, then reverification repaired 7 records and quarantined 1 expected evidence-missing record.
`mq maintenance restore-drill` without `--from-db` only compares derived exports — it does **not**
restore a database. Drop the scratch database after a successful manual rehearsal; use
`-CleanupArtifacts` to remove its temporary production-copy artifacts as well.

The approved quarterly runner is `scripts/ops/quarterly_restore_rehearsal.py`. It selects the newest
non-empty canonical export with passing audit gates, creates a uniquely named scratch database,
uses the guarded Postgres 16 rehearsal, drops only that generated database, removes successful-run
artifacts and writes a secret-free result under `var/output/audit/restore-rehearsals/`. Register the
Windows task with:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\ops\schedule_restore_rehearsal.ps1
```

The task runs at 02:00 on 01 Jan/Apr/Jul/Oct as the current interactive Windows user; the next local
run is 2027-01-01. An unattended server needs a dedicated service-account principal instead. Use
`-Unregister` on the scheduler script to remove it. See [05c — Governance](05c-governance.md#restore-drill).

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

`run_dagster.ps1` sets an absolute `DAGSTER_HOME` and starts both the webserver and daemon.
`enable_automation.ps1` reads **process environment variables**, not `.env`. Export the flags in the
same shell before running it:

```powershell
$env:ENABLE_TIER1_SCHEDULES = 'true'
$env:ENABLE_REVIEW_SLA_SENSOR = 'true'
.\scripts\ops\enable_automation.ps1 -EnableSchedules -EnableSensor
```

The script still requires the explicit `-EnableSchedules` and/or `-EnableSensor` switches. For a
from-zero walkthrough, see [05e — Dagster guide](05e-dagster-guide.md).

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
artifacts, and sets `PERSIST_TO_POSTGRES=true` and `MULTI_HOST=true`.

Run **one daemon per `DAGSTER_DATABASE_URL`**. Do not run a host `dagster dev` (which starts its own
webserver and daemon) against the same instance database as the Compose daemon: two schedulers would
double-fire automation and race the same runs. Use `dagster dev` for development or the Compose
daemon for a deployed instance, never both on one database. Set `POSTGRES_PASSWORD` in `.env`
before `docker compose up -d --wait`; Compose injects
`postgresql://<POSTGRES_USER>:<POSTGRES_PASSWORD>@postgres:5432/dagster` for its own service network.
Host-run Dagster still uses `DAGSTER_DATABASE_URL` from `.env`. A deployment that uses an external
Dagster database must override the service environment explicitly. For Compose, choose a
`POSTGRES_PASSWORD` without URI-reserved characters because the service URL interpolates it raw;
for a host-written `DAGSTER_DATABASE_URL`, percent-encode reserved characters. The init SQL creates
`dagster` only on a new `pgdata` volume; create it manually when upgrading an existing volume.

## Tracing and OTLP

The app sends traces to the Compose `otel-collector` at
`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318/v1/traces`. The collector forwards them to a
managed backend through its `otlphttp/managed` exporter, not to local-only debug output. Its settings
are collector-side variables, not Python `Settings`: `OTELCOL_EXPORTER_OTLP_ENDPOINT` is the managed
**base URL with no `/v1/traces` suffix** (the exporter appends it), and
`OTELCOL_EXPORTER_OTLP_TOKEN` is a bearer token; empty sends an empty Authorization header, so remove the `headers` block for an unauthenticated endpoint.
Both are documented in `.env.otel.example`; for Compose, **merge those values into the collector's
environment (the repo `.env` loaded by `docker-compose.yml`)**. They are deliberately absent from
`.env.example` because CI's env-sync check only accepts `Settings` keys.

Minimal spans exist for the daily pipeline and the historical backfill. Traces count as production
evidence only after the managed endpoint is deployed; see
[06 — What is left](06-whats-left.md#production-operations).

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

The internal root is not publicly trusted. Windows blocked automatic trust-store installation in
the non-interactive setup, so Chrome/Edge may show a local certificate warning. The root can be
copied from the container for optional manual trust:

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
