# 05d — Operations

Developer guide for services and automation: `bootstrap`, Dagster, `dashboard`, `topics`, `version`
and `batch`. The offline run is in [05a — Basic run](05a-basic-run.md).

## Bootstrap

`bootstrap` applies `migrations/schema.sql` idempotently and syncs the source registry. For local
Postgres writes, set `PERSIST_TO_POSTGRES=true` in `.env` first:

```bash
docker compose up -d --wait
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
while a browser-backed backfill is still running: the shared Chrome profile can be locked.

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

## Dashboard

Set `DASHBOARD_PASSWORD` in `.env`, then start the read-only Streamlit dashboard:

```bash
uv run streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1
```

The dashboard caches file reads and shows run metrics, digests, logs, coverage, review flags,
registry rows and a read-only quote browser. `mq dashboard` prints launch guidance.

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
