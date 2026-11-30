# 05e — Dagster guide

A practical, from-zero guide to the Dagster orchestration path. It answers “what is Dagster doing here, what command do I type, and what do I get out of it?”. The terse semantics live in [05 — Command reference](05-command-reference.md) and [05d — Operations](05d-operations.md#dagster-automation); this page is the walkthrough.

This page describes the files as they are in the working tree.

## 1. The mental model

You already have a pipeline that collects quotes, verifies rights, writes a digest and an audit report. Dagster does not replace it — it **wraps** it so runs are visible, schedulable and auditable instead of being a CLI command you fire and forget.

- **Asset** — a thing that gets produced (a daily digest, a backfill, an evaluation report).
- **Check** — a test against the produced artifact (rights gates, schema, thresholds).
- **Job** — a bundle of assets you can run together.
- **Schedule / sensor** — an automatic trigger. Both always default to stopped in code;
  only persisted Dagster state, the UI, or `enable_automation.ps1` can start them.

The CLI and Dagster call the same `run_daily_pipeline` service. A fix in the pipeline fixes both paths; they cannot drift.

## 2. Install and start

```powershell
cd C:\Users\lgame\Desktop\balgoveinnovations

# one-time: install the optional Dagster extra
uv sync --frozen --all-extras

# start the UI (sets DAGSTER_HOME and prints the guidance)
powershell -ExecutionPolicy Bypass -File .\scripts\ops\run_dagster.ps1
```

Open **http://127.0.0.1:3000**.

To start it by hand, `DAGSTER_HOME` must be an **absolute** path — a relative one breaks Dagster's SQLite event log:

```powershell
$env:DAGSTER_HOME = (Join-Path (Get-Location) 'var\dagster')
New-Item -ItemType Directory -Force -Path $env:DAGSTER_HOME | Out-Null
uv run dagster dev -m media_quotes.orchestration
```

`DAGSTER_HOME` points at `var/dagster/dagster.yaml`, the instance config:

- max 4 concurrent runs
- max 2 for `domain=media_quotes`
- max 1 for `work=archive_backfill` (only one long backfill at a time)
- max 1 for `collection=media_quotes` across daily, manual fetch, probe and backfill jobs

Without it Dagster uses a throwaway instance with **no limits**. A bare `dagster asset materialize`
with no `DAGSTER_HOME` is that throwaway instance.

`dagster asset materialize` executes in the calling process; it is not supervised by a running
`dagster dev` daemon. Use the UI's **Materialize** action when you want daemon-managed run history,
concurrency and termination.

**Compose daemon (deployed shape):** `docker-compose.yml` starts only a `dagster-daemon` service —
there is no webserver or run worker service. The daemon is built from the root `Dockerfile`, mounts
`./var/dagster:/var/dagster` and `./var/output:/app/var/output`, and sets `PERSIST_TO_POSTGRES=true`
and the legacy `MULTI_HOST=true` value, which is currently unused. Compose injects a
`postgres:5432/dagster` URL for its own service network;
host runs use `DAGSTER_DATABASE_URL` from `.env`. Run **one daemon per instance database**: never run
a host `dagster dev` (which starts its own webserver and daemon) against the same database, or two
schedulers will double-fire automation. Use either the local dev path above or the Compose daemon for
a given database, never both.

## 3. Command reference

| Command | What it does |
| --- | --- |
| `uv run python -m media_quotes dagster` (or `mq dagster`) | Prints current assets, checks, jobs, schedules, sensor and config hints. Generated from the loaded definitions, so it cannot go stale. |
| `uv run dagster dev -m media_quotes.orchestration` | Starts the local web UI. |
| `.\scripts\ops\run_dagster.ps1` | Same UI, but sets `DAGSTER_HOME` and prints the `mq dagster` guidance first. |
| `uv run dagster asset list -m media_quotes.orchestration` | Lists assets. |
| `uv run dagster asset materialize -m media_quotes.orchestration --select daily_quotes_digest --partition 2026-11-19` | Runs one daily digest in-process for one date; not daemon-managed. |
| `uv run dagster asset materialize -m media_quotes.orchestration --select archive_backfill -c var/backfill.yaml` | Runs the batched backfill in-process with your config file; not daemon-managed. |
| `uv run dagster job list -m media_quotes.orchestration` | Lists the three jobs. |
| `uv run dagster job execute -m media_quotes.orchestration -j governance_audit_job` | Runs the gold-set + retention governance job. |
| `uv run dagster schedule list / start / stop <name> -m media_quotes.orchestration` | Inspect or switch schedules. |
| `uv run dagster sensor list / start / stop <name> -m media_quotes.orchestration` | Inspect or switch the sensor. |
| `.\scripts\ops\enable_automation.ps1 -EnableSchedules -EnableSensor` | The safe two-step switch for automation (§6). |
| `uv run python -m media_quotes doctor` | Reports resolved settings including `dagster_home`. |

## 4. The four assets, in plain English

| Asset | What it produces |
| --- | --- |
| `daily_quotes_digest` | One day's quotes, digest Markdown, audit JSON and coverage table. Partitioned daily from **2026-10-01** to tomorrow — pick a date and materialize it. |
| `archive_backfill` | Walks a date range in **5-day batches** collecting historical articles. No network calls unless you set `execute: true` and a positive `max_cost`. |
| `manual_source_fetch` | Fetches one source; defaults to plan-only and requires `live: true` for network work. |
| `source_admission_probe` | Probes one source for admission evidence; a probe never grants rights. |
| `scheduled_blob_prune` | Tombstone-gated blob prune; plan-only unless `execute: true`. |
| `gold_set_evaluation` | Gold-set metrics against acceptance thresholds. Defaults to approved `live-feed-v3` in full/fail-closed mode; `synthetic-v1` remains available for regression checks. |
| `retention_readiness_report` | Plans monthly partition detach and blob/log cutoffs. Audit rows are never dropped. |

**Default:** `source_mode: "fixtures"` — a safe replay of synthetic files under `var/output/fixtures`. Live collection requires explicit config (`source_mode: live`). The schedules request live; a manual asset run does not.

**Governance default:** `gold_set_evaluation` uses approved `live-feed-v3` with `full: true`. It contains 47 human-approved quote labels, seven non-relevant controls, three real negatives and three confirmed obsolete IDs. RV-20's extraction regression is closed: the offline rerun measures article recall `0.92`, quote/span/metadata/category accuracy `1.0`, section accuracy `0.9787`, and speaker accuracy `0.7872` (informational). The paid-judge run recorded kappa `0.7108`, zero escalations and obsolete precision `1.0`; offline runs disable the judge. Use `gold_set: synthetic-v1` and `full: false` only for deterministic regression checks.

## 5. Checks — what they protect

Checks run automatically when an asset is materialized, and can be executed individually in the UI (Assets → asset → **Checks** → Execute). ERROR-severity checks are blocking, so a failed gate fails the job. Each check's metadata includes the `topic_id` it validated, so you can tell which topic you are looking at.

| Check | Plain-English meaning |
| --- | --- |
| `export_schema_valid` | The JSONL export reads back as strict quote records. |
| `audit_gates_pass` | The audit report says `gates_pass=true`. |
| `coverage_gaps_disclosed` | Blocked sources are reported as gaps, not silently skipped. |
| `t0_rights_boundary_enforced` | Every quote came from a rights-cleared source or a fixture; zero live fetches for blocked sources. |
| `quote_rights_limits_respected` | No quote over 60 words; all attributed. |
| `live_export_has_no_fixture_records` | A live run did not publish fixture-stamped quotes (informational skip for fixture runs). |
| `gold_set_thresholds_met` | The gold-set report passed all thresholds. |
| `retention_index_bloat_within_limit` | Measured large btree-index bloat is under the limit; fails explicitly when `pgstattuple` measurement is unavailable. |

If the pipeline ends in `status=failed` (for example, failed audit gates), the asset **fails** instead of recording a green materialization with `failed` hidden in metadata. A `partial` result — gaps that were honestly disclosed — still succeeds. Disclosed gaps are allowed; broken gates are not.

## 6. Automation — the two-step safety switch

The code defaults are always STOPPED. `ENABLE_*` values no longer change `default_status`; Dagster
persists running/stopped state. Check **Automation** before starting the daemon; do not assume a
closed UI means automation is off.

Follow [Dagster automation](05d-operations.md#dagster-automation) for the canonical PowerShell
procedure. The script loads `.env`, requires both the matching effective flag and switch, and starts
only `daily_digest_schedule` and `review_queue_sla_sensor`. The UI and persisted state remain
authoritative.

| Automation | Timing | Request |
| --- | --- | --- |
| `daily_digest_schedule` | **07:00 UTC** | `daily_quotes_digest`, `source_mode=live` |
| `tier1_six_hourly_schedule` | 00:00 / 06:00 / 12:00 / 18:00 UTC | `source_mode=live`, `tier=1` (mandatory tier-1 sources) |
| `tier2_daily_schedule` | **08:00 UTC** | `source_mode=live`, `tier=2` |
| `tier3_daily_schedule` | **09:00 UTC** | `source_mode=live`, `tier=3` |
| `review_queue_sla_sensor` | every 300s | Obsolescence review queues, >24h SLA breaches |
| `daily_blob_prune_plan_schedule` | **04:30 UTC** | `scheduled_blob_prune`, plan-only |
| `weekly_blob_prune_execute_schedule` | Monday **05:00 UTC** | `scheduled_blob_prune`, deletion |

All schedules are STOPPED in code. `enable_automation.ps1` starts only the daily schedule and review
sensor; start tier and blob-prune schedules in **Automation** or the CLI after review. Both blob-prune
schedules read `<OUTPUT_DIR>/tombstones.json`, and
execution refuses an empty manifest, a missing Postgres reference verification, or a nonzero
maintenance exit. See [05c — Governance](05c-governance.md#blob-prune).

The daily run is at 07:00 so it never overlaps a tier-1 slot. Both schedules target the same partition, so overlapping launches would write the same artifacts. `cadence_hours` in the registry is metadata, not scheduler configuration.

**SLA alerts:** on a breach the sensor logs at ERROR, writes `var/output/audit/sla-alerts.json` with the overdue IDs, and puts the path in its Dagster skip reason. It alerts only when the overdue set **changes**, so a steady breach does not spam every 5 minutes.

## 7. Backfill walkthrough

**Step 1 — config** at `var/backfill.yaml`:

```yaml
ops:
  archive_backfill:
    config:
      execute: false          # plan first — makes NO network calls
      start: "2026-10-01"
      end: "2026-10-31"
      batch_days: 5
      topic_id: ukraine-war
      source_ids: [bbc, reuters]
      browser: true           # Reuters needs the headful browser
      retry_empty: true
      retry_partial: true
      inference: offline
```

**Step 2 — plan (free, safe):**

```powershell
$env:DAGSTER_HOME = (Join-Path (Get-Location) 'var\dagster')
uv run dagster asset materialize -m media_quotes.orchestration --select archive_backfill -c var/backfill.yaml
```

Read the `plan` metadata: batch ranges and estimated calls/cost. No `max_cost` is needed for a plan.

**Step 3 — execute.** Change to `execute: true`, add a positive `max_cost` (e.g. `50`) and launch
from **Assets → archive_backfill → Materialize** for daemon-managed execution. The in-process CLI
command from step 2 remains available for local/offline use, but it is not supervised by the UI.
Enforced rules:

- span capped at 365 days; `max_cost` must be positive and finite
- batches run sequentially, one at a time via the `work=archive_backfill` tag
- a batch with `skipped`/`pending` days fails the asset; Dagster's one retry re-enters the range, and completed batches are no-ops
- a blocked *page* is a normal gap in the manifest; a source-wide discovery breakdown fails the batch unless `accept_source_gaps: true`

**Step 4 — resume** by rerunning the same config. `retry_empty` re-enters empty days and
`retry_partial` re-enters days with disclosed gaps. Never delete a manifest to force a replay. See
[05b — Collection](05b-collection.md#dagster-batch-backfill) for scaling and canary guidance.

## 8. Reading the UI

- **Assets** — one row per asset. Click one for partitions, run history and materialization metadata.
- `daily_quotes_digest` shows quote/gap/reject counts, a per-source coverage **table**, links to digest/export/audit files and inline Markdown previews.
- **Checks** tab — pass/fail with `topic_id`, counts and reason.
- **Runs** — every execution with logs. Pipeline summaries are structured, secret-redacted JSON with a `run_id` you can correlate to the audit file.
- **Automation** — schedule/sensor status and ticks. SLA breaches appear here and in `var/output/audit/sla-alerts.json`.

## 9. Quick recipes

```powershell
# See what is configured right now
uv run python -m media_quotes dagster

# Replay one day safely (fixtures)
uv run dagster asset materialize -m media_quotes.orchestration --select daily_quotes_digest --partition 2026-11-27

# Verify governance against the real live-feed candidate (expected to fail until human labels are approved)
uv run dagster job execute -m media_quotes.orchestration -j governance_audit_job

# Run the same fail-closed evaluation directly
uv run python -m media_quotes eval --gold-set live-feed-v3 --full

# Persist run rows and audit events to Postgres (set before starting the UI)
$env:PERSIST_TO_POSTGRES = 'true'
```

## 10. Deliberate limits

- `mq dagster` is guidance only; it never starts or materializes anything.
- Live collection is not yet UI-only. `mq ... --live` and `dagster asset materialize` still execute
  in the caller, while UI materialization is daemon-managed. The migration is open work in
  [06 — What is left](06-whats-left.md).
- `archive_backfill` is a single asset with internal batches, not per-batch Dagster partitions. Completed batches no-op, so finer partitions would add machinery without changing behaviour.
- SLA alerts are a durable JSON file, an ERROR log and a UI skip reason. There is no Slack/email/webhook sink in this codebase.
- Runs that previously showed green with failed gates now show as failed — expected after the fail-closed change.
 — expected after the fail-closed change.
