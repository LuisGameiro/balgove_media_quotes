# 08 — Capabilities and operations

This is the operator's map of what the Media Quotes Collection System can actually do in this checkout. It combines the full command and script surface, the 26-source registry, Postgres/Neon, Streamlit and Dagster runbooks, and a prioritised audit backlog. The [command reference](05-command-reference.md) and its concern guides remain the detailed semantics; this page answers “what can I run, and what will it do?”.

Snapshot date: 2026-11-27. The repository has extensive uncommitted work, so this page describes the files as they are in the working tree, not necessarily the last commit. Generated runtime files under `var/output/` are gitignored and are not portable evidence.

## At a glance

The system is a rights-gated Python CLI plus optional dashboard and orchestration. Its default is an offline fixture replay that needs no network, database or paid model. Network collection, database writes and live inference are explicit opt-ins.

| Area | What exists today | Main gate or limit |
| --- | --- | --- |
| Collection | Fixtures, RSS and sitemap discovery, archive backfill, downloaded blobs, PDF/HTML extraction, rendered fallback, Reuters browser route | T0 rights gate at the HTTP boundary; live mode never falls back to fixtures |
| Processing | Topic gate, exact-span verification, attribution and junk checks, section assignment, deduplication, rights word/attribution limits, provenance tags | Deterministic rules decide what is a quote; models never choose or verify quotes |
| Outputs | 14-day Markdown digest, strict JSONL quotes, audit JSON/Markdown, correlated JSONL logs, raw blobs, proof reports, context packs | Canonical daily paths belong to complete, unfiltered live runs |
| Storage | Local files by default; Postgres when `PERSIST_TO_POSTGRES=true`; optional derived Neo4j projection | Postgres is authoritative in persistent mode; no downgrade migration |
| Interfaces | `mq` CLI, read-only Streamlit dashboard, Dagster assets/jobs/schedules/sensor | Dashboard is internal-only; automation defaults stopped but local/persisted state can override |
| AI | Local deterministic stand-in; OpenRouter with pinned snapshots, decision cache, translation, judge, missed-quote audit, opt-in data audit, batch workflow | Live inference needs a key, pinned model and Postgres caching; the data audit never publishes quotes |
| Governance | Gold-set evaluation, review queue and SLA sensor, retention plan, restore comparison, tombstone-gated blob prune, fixture purge | Human rights and obsolescence evidence is still pending |

Commands use `0` for success, `1` for validation or threshold failure, `2` for partial success with
disclosed gaps, and `3` for configuration or T0-gate errors where applicable. Not every command can
emit every code. An exit `2` from `mq run` is a completed report with gaps, not a crash.

## Command surface

The canonical command and flag table lives in
[05 — Command reference](05-command-reference.md). This document records capabilities and operating
behaviour rather than duplicating the parser surface.

Important behaviour:

- `run` chooses one source mode: `--live` wins over `--from-blobs`; otherwise it replays fixtures.
- `run --tier` is scoped. Complete unfiltered live/archive runs own canonical daily paths; partial
  runs write under `var/output/*/runs/<scope>/`.
- `fetch` plans by default and writes no database rows.
- `run --live` caps each source at `LIVE_ARTICLE_LIMIT` articles, default 5.
- `backfill` and `audit quotes`/`audit data` are plan-only unless `--execute` is passed.
- `--execute` and `--dry-run` are mutually exclusive where both exist.
- `audit`, `digest`, `export` and `maintenance restore-drill` select a provenance tree.
- `dashboard` and `dagster` print guidance only; use the PowerShell launchers to start processes.

## Script surface

The canonical script inventory, flags, defaults and side effects live in
[`scripts/README.md`](../scripts/README.md). It covers CI gates, operator workflows, focused
diagnostics, deterministic generators, one-off migrations, deliverable packaging and machine setup.

Key safety defaults:

- CI and fixture generators are offline.
- `test_scraper.py` uses focused subcommands; only `feed` and `live` perform network calls.
- `brute_discover.py` plans by default and requires `--execute` plus an approved brute route.
- Migration scripts plan by default and require `--execute`.
- `blob_prune_scheduled.ps1` plans by default and requires `-Execute` for deletion.
- `run_all.ps1` is a thin demo wrapper, not a production scheduler.
## Sources and rights

There are 26 active registered sources in `data/sources/*.json`; `data/sources.csv` and `data/source_topic_routes.csv` are generated mirrors. Twenty-three carry an operator-attested licence reference; AP, Guardian Open Platform and NYT APIs are blocked as unlicensed with empty references. Twelve are enabled: Reuters, BBC, Guardian, DW, Al Jazeera, Interfax-Ukraine, Kyiv Independent, The Hindu, The Indian Express, TASS, Xinhua and Global Times. Anadolu is archived under `data/retired_sources/` solely for approved gold-set evaluation, and Yonhap is deleted. Approval is not independently verified legal proof, and route approval is separate from runtime health.

The T0 gate in `src/media_quotes/registry.py` marks a source usable only when it is enabled, has approved rights and a licence reference, has a permitted access mode, and uses an enumerable discovery method other than `web`. `availability_status` and `tier_block` are informational fields; they do not change the `usable` result. Reuters is therefore T0-usable despite its blocked route.

| Source | Tier | Enabled | Language | Claim-only | Availability | Discovery |
| --- | --- | --- | --- | --- | --- | --- |
| Reuters | 1 | yes | en | no | blocked | dated sitemap walk |
| BBC News | 1 | yes | en | no | live | RSS daily, sitemap index archive |
| AP | 5 | no | en | no | blocked | RSS |
| Bloomberg | 5 | no | en | no | partial_body | licensed_database |
| FT | 5 | no | en | no | partial_body | RSS |
| The Economist | 5 | no | en | no | blocked | RSS |
| The Guardian | 3 | yes | en | no | live | RSS and topic RSS |
| DW | 3 | yes | en | no | live | RSS |
| Le Monde | 4 | no | fr | no | live | RSS |
| Al Jazeera | 2 | yes | en | no | live | sitemap |
| Kyiv Independent | 3 | yes | en | no | live | RSS |
| Ukrainska Pravda | 4 | no | uk | no | live | sitemap |
| Suspilne | 4 | no | uk | no | live | sitemap |
| Interfax-Ukraine | 2 | yes | en | no | live | sitemap |
| The Hindu | 3 | yes | en | no | partial_body | RSS |
| The Indian Express | 3 | yes | en | no | partial_body | RSS |
| SCMP | 5 | no | en | no | partial_body | RSS |
| Kyodo News | 5 | no | en | no | accessible_no_quotes | RSS |
| GDELT | 5 | no | en | no | discovery_only | licensed_database |
| Guardian Open Platform | 5 | no | en | no | discovery_only | API |
| New York Times APIs | 5 | no | en | no | blocked | RSS |
| RT | 5 | no | en | yes | blocked | RSS |
| TASS | 3 | yes | en | yes | live | RSS |
| RIA Novosti | 5 | no | ru | yes | accessible_no_quotes | RSS |
| Xinhua | 3 | yes | en | yes | live | RSS |
| Global Times | 3 | yes | en | yes | live | RSS |

Five active state-controlled sources are claim-only: RT, TASS, RIA Novosti, Xinhua and Global Times. Their material is labelled perspective and never treated as established fact.

BBC has a working daily RSS route and a lower-priority archive sitemap index for backfill. Reuters has no daily feed; its archive route walks dated HTML sitemap pages and usually needs the opt-in headful Playwright browser. Individual blocked Reuters pages remain disclosed gaps. Twelve Tier 1–3 sources are enabled; AP is Tier 5 and blocked as unlicensed, and Tier 4–5 remain disabled by operator choice. The Hindu and The Indian Express remain partial-body gaps.

Translation rights are approved for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk and RIA/ru; Reuters, BBC and the remaining routes are still unconfirmed. `TRANSLATION_MODE=off` remains the default. Enabling `translate` uses the approved routes only and still requires the pinned provider/model configuration.

### Onboarding another source

1. Run `mq sources --action add --source-id ID --homepage-url URL --feed-url URL --topic TOPIC`.
2. Complete the rights, access-mode, canonical URL, first-hand and archive-depth review by hand.
3. Edit the generated JSON config to set `enabled: true` only after approval; the CLI has no enable action.
4. Run `mq sources --action sync-csv`, then `mq doctor`.
5. Probe with `mq sources --action probe --source-id ID --live`; this grants no rights.
6. Canary with `mq backfill --from DATE --to DATE --source-id ID --max-cost N --execute --live`, then widen the range.

A secondary `ai-policy` topic pack exists with a Guardian topic RSS route. Guardian is disabled and there is no labelled gold set for that topic, so treat it as scaffolded rather than production-ready.

## Postgres and Neon

Local Compose starts Postgres 16 and, with the `graph` profile, Neo4j. External Postgres, including Neon, uses the same SQLAlchemy/psycopg path; no application code assumes localhost except the default derived URL.

### Local Postgres

```powershell
docker compose up -d --wait postgres
uv run python -m media_quotes bootstrap
uv run python -m media_quotes run --date 2026-11-23 --live
```

Set `POSTGRES_PASSWORD` in `.env` before the first `docker compose up`; named volumes keep their original credentials. Set `PERSIST_TO_POSTGRES=true` for writes.

### Neon or another external Postgres

Neon speaks the standard Postgres wire protocol and requires TLS. Copy the connection string from the Neon console and change the scheme to the explicit psycopg driver:

```dotenv
DATABASE_URL="postgresql+psycopg://USER:PASSWORD@EP-ID-pooler.REGION.aws.neon.tech/DB?sslmode=require"
PERSIST_TO_POSTGRES=true
```

Use the pooled endpoint for normal application traffic. If bootstrap or partition DDL is rejected by the pooler, use the direct endpoint for that one operation. The configured database role needs DDL privileges because `mq bootstrap` applies `migrations/schema.sql` directly.

Then run:

```bash
uv run python -m media_quotes preflight --no-probe
uv run python -m media_quotes bootstrap
uv run python -m media_quotes doctor
uv run python -m media_quotes run --date 2026-11-23 --live
```

`preflight --no-probe` avoids Docker checks that are irrelevant to a managed database. Keep the real connection string out of tracked files and CI logs.

### What Postgres stores

The consolidated schema defines `sources`, `pipeline_runs`, `articles`, `quotes`, `quote_classifications`, `obsolescence_flags`, `digests`, `audit_events`, `gold_set_labels`, `eval_runs`, `decision_cache` and `storage_partitions`. Quotes carry content hashes, offsets, DOM paths, verification details, provenance, topic status, translation metadata and licence references. They also carry `speaker` and `speaker_resolved`; a byline in `article_author` is not a speaker. Audit events are partitioned by month.

Idempotent upserts protect business rows; decision-cache writes survive later pipeline rollbacks. Quote text and offsets are intended to be immutable. Audit partitions are provisioned for the current and next UTC month at bootstrap and on runtime audit writes; rows already in `DEFAULT` are moved before attachment. Retention reads physical partitions from `pg_inherits` and exposes unpartitioned rows. Runtime connections have configurable connect/statement timeouts and pool bounds; bootstrap DDL disables the statement timeout. There is no Alembic chain and no downgrade migration; rollback is backup and restore.

### Postgres-backed workflows

| Goal | Command or tool |
| --- | --- |
| Apply schema and sync sources | `mq bootstrap` |
| Persist a daily run | Set `PERSIST_TO_POSTGRES=true`, then `mq run --date DATE --live` |
| Read audit events | `mq logs --run-id ID [--trace-id ID]` |
| Export from Postgres | `mq export --from-db --provenance live_feed --date DATE` |
| Regenerate a digest from DB records | Export first, then `mq digest --provenance live_feed --date DATE` |
| Project quotes into Neo4j | `mq graph sync --from-db` |
| Review fixture rows before deletion | `mq maintenance purge-fixtures` |
| Delete fixture rows | `mq maintenance purge-fixtures --execute` |
| Inspect retention readiness | `mq maintenance retention` |
| Compare a restored export | `mq maintenance restore-drill --provenance live_feed`; add `--from-db --reference PATH` to verify Postgres |
| Repair rejected speakers | `python scripts/migrations/repair_speakers.py [--execute]` |
| Re-verify exported quotes against stored evidence | `mq maintenance reverify` (dry-run); recovers speakers from stored text, then `--execute` backs up, repairs, quarantines and regenerates derived artifacts |
| Rehearse a real backup/restore into scratch | `powershell -File .\scripts\ops\backup_restore_rehearsal.ps1 -ScratchDatabaseUrl URL -DrillDate DATE` (local scratch rehearsal passed 2026-11-28) |
| Audit stored data and optionally apply validated speakers | `mq audit data --date DATE [--execute --apply] --max-cost N` |
| Ad-hoc queries | `psql` with the connection string, or the Neon SQL editor |

The dashboard shows read-only row counts for `sources`, `articles`, `quotes`, `pipeline_runs` and an estimate for `audit_events`. It is not a SQL console. `restore-drill` compares exports or Postgres records with `--from-db`; it does not restore a database.

`scripts/ops/backup_restore_rehearsal.ps1` is the real rehearsal path: it pg_dumps the production `DATABASE_URL`, pg_restores into an empty, distinct scratch database, then runs `mq bootstrap`, `mq doctor`, `mq maintenance restore-drill --from-db`, and finally `mq maintenance reverify --execute`. Safety guards refuse a scratch URL sharing the production host/port/database or reusing its database name, refuse a non-empty scratch database, and redact URLs from logs. Native client tools are required unless `-PostgresClientImage` is supplied. Legacy `live_bing` retag stays explicit via `-AllowLegacyRetag`. Operator evidence records a successful 2026-11-28 Postgres 16 rehearsal: 7 records repaired and 1 expected quarantine.

`scripts/ops/quarterly_restore_rehearsal.py` automates the guarded path with a unique scratch database and cleanup. Production service-account registration is documented in [05d — Operations](05d-operations.md#production-registration-runbook); no task is registered on this local host. Results are written under `var/output/audit/restore-rehearsals/`.

Production cautions: take backups before destructive commands, keep one writer per backfill manifest scope, and enable `PERSIST_TO_POSTGRES=true` so Postgres advisory locks serialize artifact writes. Multi-host deployments also need a shared blob volume; the legacy `MULTI_HOST` setting is unused. Cost ceilings are estimates, not provider spend caps.

## Streamlit dashboard

Start it locally with a password in `.env`:

```bash
uv run streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1
```

`DASHBOARD_PASSWORD` is required; the app also accepts `st.secrets`. Remember-me tokens are signed with a separate `DASHBOARD_TOKEN_SECRET` (env or `st.secrets`), never with the password; the dashboard refuses to render if either value is missing. The app binds to `127.0.0.1` by default, has XSRF protection, and locks a session for 15 minutes after five failed attempts. The stateless “remember me” cookie is valid for 7 days. Deploying without the token secret invalidates all existing cookies, and changing `DASHBOARD_PASSWORD` still invalidates them because each token is bound to the current password. The shipped `.streamlit/config.toml` sets `showErrorDetails = false` only for uncaught Streamlit tracebacks, and only when Streamlit loads that config directory (normally when launched from the repo root). The dashboard still renders its own operational diagnostics to an authenticated viewer, including Postgres query errors and Neo4j status details, so this setting is not a general error-redaction control.

The dashboard has eight tabs:

| Tab | Contents |
| --- | --- |
| Overview | Run date, verified quotes, coverage gaps, pending reviews, registered sources, latest five quotes |
| Digests | Canonical Markdown digests only |
| Quotes | Read-only governed JSONL browser with text, source, speaker, section, date and obsolete filters |
| Articles | Collected article metadata with title/URL filters and paging |
| Sources | Source registry (T0 gate), per-source coverage, 7/14/30-day heatmap, gaps by reason and details |
| Data | Review queue, schema summary, Postgres counts and Neo4j summary when enabled |
| Graphs | Neo4j divergence, speaker timeline, GraphRAG context, quote network and lineage |
| Logs | Recent structured log events from every JSONL log, newest by modification time |

The quote browser loads the newest 500 governed records by default; callers can request all records. It never shows article bodies. Fixture and scoped artifacts are filtered from the main views.

Local HTTPS is active at `https://dashboard.localhost:8443` with `https://localhost:8443` as a fallback.
`docker/caddy/Caddyfile` uses Caddy's internal CA and publishes port 8443 only on `127.0.0.1`; no
public DNS or public certificate is required. The internal root is not publicly trusted, so the
browser can show a local certificate warning until an operator imports the root manually.

Deployment is still open work. For any hosted deployment, use HTTPS and a reverse proxy with real access control. The custom auth cookie is set by JavaScript and is not HttpOnly; the per-session lockout is not a distributed rate limit. The `dashboard` extra now requires `streamlit>=1.55`, because the app uses `st.tabs(on_change=...)` and other 1.55-era component APIs; the lockfile pins a newer version, so the locked environment works. Older Streamlit releases are not covered by that declaration.

## Dagster

Dagster wraps the same pipeline service used by the CLI. It adds rich run metadata, asset checks, partitions, schedules and a review SLA sensor. Persistence is opt-in through `.env` or asset config.

The current checkout has two live launch models. UI materialization is daemon-managed and appears in **Runs** with logs, concurrency and termination. `dagster asset materialize` and direct `mq ... --live` commands execute in the calling process; they are not supervised by the UI daemon. Live collection is not yet Dagster-only.

| Asset or job | Purpose |
| --- | --- |
| `daily_quotes_digest` | Daily partitioned collection and audit from 2026-10-01 |
| `archive_backfill` | Operator-launched date-range backfill in five-day batches |
| `gold_set_evaluation` | Gold-set metrics; defaults to approved `live-feed-v3` with `full=true` |
| `retention_readiness_report` | Observed-month retention plan |
| `daily_quotes_digest_job` | Daily digest job |
| `archive_backfill_job` | Batched archive job, tagged to run one at a time |
| `governance_audit_job` | Gold-set and retention assets |
| `scheduled_blob_prune` | Tombstone-gated blob prune; plan-only unless `execute: true` |
| `scheduled_blob_prune_job` | Blob-prune job used by both prune schedules |
| `daily_blob_prune_plan_schedule` | Daily 04:30 UTC plan; code default stopped |
| `weekly_blob_prune_execute_schedule` | Monday 05:00 UTC deletion; code default stopped, needs a reviewed manifest |
| `daily_digest_schedule` | Daily 07:00 UTC; code default stopped, check local/persisted state |
| `tier1_six_hourly_schedule` | Every six hours; code default stopped, check local/persisted state |
| `tier2_daily_schedule` | Daily 08:00 UTC; code default stopped, check local/persisted state |
| `tier3_daily_schedule` | Daily 09:00 UTC; code default stopped, check local/persisted state |
| `review_queue_sla_sensor` | Checks review queues every five minutes; code default stopped, check local/persisted state |

Asset checks cover export schema, audit gates, gap disclosure, T0 boundary, quote rights limits, live-export provenance, gold-set thresholds and measured index bloat. The bloat check fails explicitly when measurement is unavailable rather than passing on a hardcoded zero.

### Development commands

These `asset materialize` commands are in-process. Use them for local/offline work; use the UI's
**Materialize** action for daemon-managed live runs.

```bash
uv run dagster dev -m media_quotes.orchestration
uv run dagster asset materialize -m media_quotes.orchestration --select daily_quotes_digest --partition 2026-11-23
uv run dagster asset materialize -m media_quotes.orchestration --select "gold_set_evaluation,retention_readiness_report"
```

Set an absolute `DAGSTER_HOME` so the repository instance config and its concurrency limits apply:

```powershell
$env:DAGSTER_HOME = (Join-Path (Get-Location) "var\dagster")
New-Item -ItemType Directory -Force -Path $env:DAGSTER_HOME | Out-Null
uv run dagster asset materialize -m media_quotes.orchestration --select archive_backfill -c var/backfill.yaml
```

The instance config sets a one-run limit for daemon-managed `work=archive_backfill` runs. A bare
`dagster asset materialize` without `DAGSTER_HOME` uses a throwaway instance, executes in the caller
and does not provide the UI daemon's queue or concurrency control.

### Backfill config

The `archive_backfill` asset accepts `start`, `end`, `batch_days`, `execute`, `max_cost`, `topic_id`, `source_ids`, `retry_empty`, `retry_partial`, `browser`, `inference`, `accept_source_gaps`, `allow_paid` and `max_calls`. `execute: false` is a network-free plan. Execution requires a positive `max_cost`. `inference: env` does not authorise paid calls by itself; `allow_paid: true` also requires a positive `max_calls`.

The gitignored `var/backfill.yaml` currently has `execute: true`, `browser: true`, Reuters only, `accept_source_gaps: true` and the window 2026-10-01 to 2026-11-27. Review it before running. Completed batches are skipped on re-run; changing `batch_days` or switching between CLI and Dagster starts fresh manifests. `retry_empty` re-enters empty days and `retry_partial` re-enters days with disclosed gaps.

### Automation and production

Schedules and the sensor always default to stopped in code. `ENABLE_*` values are request flags for
`enable_automation.ps1`, not default-status overrides. The script loads `.env` before checking them,
so `.env` values can replace exported process values. Check `mq dagster` and **Automation** because
persisted state is authoritative.

`scripts/ops/enable_automation.ps1` starts only `daily_digest_schedule` and
`review_queue_sla_sensor` when the matching switches are supplied. It does not start tier or
blob-prune schedules. `daily_blob_prune_plan_schedule` (04:30 UTC) and
`weekly_blob_prune_execute_schedule` (Monday 05:00 UTC) must be started explicitly in the UI or CLI
after an operator reviews the manifest. Both read `<OUTPUT_DIR>/tombstones.json`; execution refuses
an empty manifest, a missing Postgres reference verification, or a nonzero maintenance exit. See
[05c — Governance](05c-governance.md#blob-prune).

For a deployed instance, `docker-compose.yml` runs a single `dagster-daemon` service built from the
root `Dockerfile` — there is no webserver or run worker service. It requires `DAGSTER_DATABASE_URL`
for Postgres-backed instance storage and mounts `./var/dagster:/var/dagster` plus
`./var/output:/app/var/output`; it also sets `PERSIST_TO_POSTGRES=true` and the legacy
`MULTI_HOST=true` value, which is currently unused. Run
**one daemon per `DAGSTER_DATABASE_URL`** and never run a host `dagster dev` against the same
instance database, or two schedulers will double-fire automation. Compose injects a
`postgres:5432/dagster` URL for its own service network; host runs use `DAGSTER_DATABASE_URL` from
`.env`, and external deployments must override the service environment explicitly. The local `dagster dev` process and
SQLite instance remain development tools; a standalone `dagster-daemon run` needs your own durable
instance and code location.

## Common runbooks

### Offline demonstration

```bash
uv run python -m media_quotes doctor
uv run python -m media_quotes preflight --no-probe
uv run python -m media_quotes run --date 2026-11-23
uv run python -m media_quotes audit --date 2026-11-23
uv run python -m media_quotes eval --gold-set synthetic-v1
```

Expect fixture output under `var/output/*/fixtures/`. Exit `2` is a disclosed gap.

### Live BBC daily collection

```bash
uv run python -m media_quotes run --date 2026-11-23 --live
uv run python -m media_quotes audit --date 2026-11-23 --provenance live_feed
```

Reuters will be reported as a gap until a licensed daily endpoint is supplied.

### Fetch then ingest blobs

```bash
uv run python -m media_quotes fetch --source-id bbc --live
uv run python -m media_quotes run --date 2026-11-23 --from-blobs
```

Use BBC for the working example; Guardian is disabled and fails the T0 gate.

### Estimate then execute a backfill

```bash
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50 --source-id bbc --execute --live
```

For Reuters, add `--browser`, install Playwright's bundled Chromium and do not overlap two runs using the same browser profile:

```bash
uv sync --frozen --all-extras --group render
uv run playwright install chromium
uv run python -m media_quotes backfill --from 2026-10-01 --to 2026-10-02 --source-id reuters --max-cost 50 --execute --live --browser --retry-partial
```

### Opt-in data audit

```bash
uv run python -m media_quotes audit data --date 2026-11-23 --provenance live_feed --max-cost 10
uv run python -m media_quotes audit data --date 2026-11-23 --provenance live_feed --max-cost 10 --execute --apply
```

The first command is a free plan. `--execute` makes pinned model calls; `--apply` writes only validated speakers to Postgres and logs each change. Re-run `mq run` to regenerate the dated exports.

### Live inference and graph

```dotenv
LLM_PROVIDER=openrouter
LLM_MODEL_SNAPSHOT=openai/gpt-4o-mini-2024-07-18
OPENROUTER_API_KEY=your-key
PERSIST_TO_POSTGRES=true
SYNC_TO_NEO4J=true
NEO4J_PASSWORD=your-password
```

Then start the graph profile and project records:

```bash
docker compose --profile graph up -d
uv run python -m media_quotes graph init
uv run python -m media_quotes graph sync --from-db
uv run python -m media_quotes graph context --max-tokens 4000
```

Postgres and JSONL graph sync exclude fixture quotes unless `--include-fixtures` is supplied. Quote nodes
carry `provenance`; analytical queries and context packs exclude fixtures. Sync metadata is scoped
by topic, provenance, scope, and report date, with run id and skipped-fixture counts. Legacy
singleton metadata is removed on the next sync.

### Governance and maintenance

```bash
uv run python -m media_quotes review --action list
uv run python -m media_quotes review --action decide --quote-id Q-20261123-001 --verdict confirmed
uv run python -m media_quotes retention
uv run python -m media_quotes restore-drill --provenance live_feed
uv run python -m media_quotes blob-prune --tombstones var/tombstones.json
uv run python -m media_quotes blob-prune --tombstones var/tombstones.json --execute
uv run python -m media_quotes purge-fixtures
```

Take a database backup before either destructive `--execute` command. `restore-drill` only compares
exports; for a real backup/restore rehearsal, supply a distinct, **empty** scratch database and a
canonical `live_feed` export for the drill date:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\ops\backup_restore_rehearsal.ps1 `
  -ScratchDatabaseUrl 'postgresql+psycopg://news:news@127.0.0.1:5432/mq_scratch' -DrillDate 2026-11-23
```

Operator evidence records a successful real scratch restore rehearsal; the tooling remains ready for
repeat runs. After a successful rehearsal, drop the scratch database and retain the scratch artifact
directory for diagnosis.

## Current workspace evidence

The full repository gate passes: env sync, data validation, docs QA, Ruff, mypy, basedpyright,
both synthetic evaluations, package build, CLI smoke, requirements freshness and 2,001 tests with
90.58% coverage. Local Postgres/Neo4j integration tests pass, and the
`media-quotes:principal-fixes` Docker image builds successfully. Container runtime smoke testing is
blocked by the local Docker environment: both the project image and the unmodified
`python:3.12-slim` base image fail with `input/output error`. The local `.env` must include
`DASHBOARD_TOKEN_SECRET` and `OPENROUTER_MAX_COMPLETION_TOKENS`; add them from
`.env.example` without committing the credential file. See
[09 — Review required](09-review-required.md#integrated-review--2026-11-28).

Production-readiness staging evidence is summarized in `var/output/audit/production-readiness-2026-11-28.json`: the one-day Reuters sample was blocked by HTTP 401/404, the real scratch restore passed, Caddy HTTPS returned 200, the authorized Tier-1 partition passed all six asset checks with `partial` status, and the 60-second/10-reader load test passed with zero errors and no increase in idle transactions. The quarterly runner passed a real rehearsal; production service-account registration is documented and no local task remains registered. Public dashboard reachability is not required.

The local workspace contains canonical digests, quotes and audits from 2026-10-01 through 2026-11-28. A generated `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md` reports a completed 57-day Dagster batch run with 1,200 quotes, 429 gaps and no fatal discovery issues, using BBC RSS plus the Reuters browser route. Individual Reuters pages still show many HTTP 401/404 gaps. These files are gitignored and are point-in-time workspace evidence, not portable production proof.

Fixture evaluation now anchors its 14-day verification window to the gold set's labelled dates. A current offline rerun passes both synthetic sets: article, quote, exact-span and metadata recall are `1.0`, and false-quote rate is `0.0`. `synthetic-v2` measures topic recall at `0.859` and topic precision at `1.0`, both above the unchanged thresholds. These are synthetic checks, not proof of real-source completeness.

Dagster defaults to approved `live-feed-v3` in full mode: 32 real articles across ten sources, 47 human-approved quote labels, seven non-relevant controls, three real page-furniture negatives and three human-confirmed obsolete IDs. RV-20's extraction regression is closed: the offline rerun measures article recall `0.92`, quote/span/metadata/category accuracy `1.0`, section accuracy `0.9787`, and speaker accuracy `0.7872` (informational). The paid-judge run recorded kappa `0.7108`, zero escalations and obsolete precision `1.0`; offline runs disable the judge. Topic rule 1.3.1 accepts all 25 relevant articles and rejects all seven controls: topic recall and precision are `1.0`, with false-positive rate `0.0`. Labels and thresholds are unchanged. Cached blobs from disabled or retired sources are replayed with evaluation-only source metadata; production collection rights remain unchanged.

A speaker cleanup on 2026-11-27 found 370 stored speakers rejected by the deterministic name policy (pronouns, countries, organisations, all-caps acronyms and page furniture). With `--execute`, `scripts/migrations/repair_speakers.py` cleared those fields and appended 370 `speaker_repair` audit events; a preview re-run now reports zero suspects. The approved historical v3 run measured `speaker_accuracy=0.9149`; the current offline extraction run measures `0.7872`. This remains informational rather than an acceptance threshold. Surface-name aliases such as `Peskov` → `Dmitry Peskov` now verify correctly, while bare cues and byline-as-speaker remain invalid. Speaker extraction remains partial, especially for live BBC text, so a fresh backfill will leave some quotes unresolved rather than inventing a name.

The completed 57-day run is local point-in-time evidence. It does not establish production
readiness, legal sign-off or real-source completeness. Live collection paths are not yet centralized
behind a single Dagster-only control plane; the approved policy is soft guidance, not a strict block.

## Remaining work

See [06 — What is left](06-whats-left.md) for the single canonical backlog, including live-control-plane work, dashboard/extraction gaps, production hardening and owner sign-off.

## What is not currently possible

- Automatically approve rights or enable a disabled source; `mq sources --action add` only scaffolds a blocked config.
- Publish translated Reuters or BBC quotes; translation rights are unconfirmed.
- Use a public multi-user dashboard with roles; the dashboard is a password-gated internal reader.
- Regenerate a digest directly from Postgres; export to the local store first.
- Restore a database from the CLI; `restore-drill` only compares exports.
- Delete old partitions via CLI; `retention` is a read-only plan and blob deletion requires tombstones.
- Use third-party discovery fallback; Bing support was removed.
- Start every live acquisition path from the Dagster UI; direct CLI and in-process materialization
  still exist in this checkout.
- Claim production completeness from the current local artifacts; real-source recall and human evidence remain open.

For implementation history and rationale, see [07 — Decision log](07-decision-log.md). For remaining owner decisions, see [06 — What is left](06-whats-left.md).
