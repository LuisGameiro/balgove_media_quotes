# 02 — Architecture

This is the system map: where data comes from, which component owns each decision, and where the
deterministic/model, registry/HTTP and canonical/scoped boundaries sit. The same pipeline is exposed
by the CLI and by Dagster; Postgres is authoritative when persistence is enabled.

## Stack

Python 3.12+, Pydantic v2 strict models, SQLAlchemy 2 Core with psycopg, httpx and trafilatura for
live HTML, structlog with OpenTelemetry for logs and traces, Dagster for daily partitions and
Streamlit for the read-only dashboard. `uv` and `uv.lock` pin the environment. Neo4j is an optional
derived projection.

## Main flow

1. `ingestion/collect.py` loads JSON source configs, the CSV mirror, a topic pack and registry rows;
   `cli/run.py` calls it, then `pipeline.run_daily_pipeline`.
2. The pipeline processes fixture references, cached blobs or articles collected in the same run.
   `mq run --live` and `mq backfill ... --execute --live` use official feeds and sitemaps first;
   Third-party discovery is not used. `mq fetch --live` is a separate download step.
3. Verification stages apply a deterministic pre-filter, then check exact span, metadata,
   attribution, first-hand evidence and policy flags.
4. Curation assigns sections and removes duplicates; the rights guard applies word and attribution
   limits; digest and export write the artifacts. Module locations are in
   [04 — Repository structure](04-repository-structure.md).
5. `_audit_report` builds the audit JSON and Markdown; `db/repository.py` persists rows when
   persistence is enabled.
6. `cli/app.py` dispatches commands; `orchestration.py` exposes the same pipeline as a Dagster asset
   with checks, schedules and a review sensor. Its `archive_backfill` asset walks a selected date
   range in 5-day batches, each delegating to the same `run_historical_backfill` service as the CLI.

The topic gate and optional topic judge are built once per collection and reused for every article.
Malformed feed XML and per-article failures are disclosed as gaps without aborting the run.

## Boundaries

- **Registry and rights.** `data/sources/*.json` is authoritative; `sources.csv` is a generated
  mirror. `registry.py` defines the T0 gate, and `src/media_quotes/ingestion/fetch.py` enforces it at the HTTP boundary.
- **HTTP.** `src/media_quotes/ingestion/fetch.py` uses timeouts, connection limits, a 10 MB byte cap, HTTPS-only host allowlists
  and DNS-validated IP pinning with the original Host and TLS SNI preserved. Redirects are rejected
  unless safe following is enabled. A shared token bucket spaces requests.
- **Extraction.** Static HTML and PDF are the default. `EXTRACTION_FALLBACK=rendered` uses headless
  Chromium for JS-heavy pages and needs the `render` group. Reuters backfill instead uses an opt-in
  **headful** Playwright browser for its challenge; neither path changes the source gate. Both use
  Playwright's bundled Chromium (no system Chrome channel), installed with
  `uv sync --frozen --all-extras --group render` followed by `uv run playwright install chromium`.
  The browser route is limited to approved Reuters URLs: Playwright re-resolves DNS after preflight,
  so it does not provide the HTTP path's IP pinning.
- **LLM.** `src/media_quotes/ai/llm_live.py` checks pinned snapshots, consults the decision cache, blocks obvious
  instruction overrides and rejects refusal or incomplete output. Live OpenRouter use requires
  Postgres. A failed section inference is disclosed in the digest with a fixed marker and an audit
  event; quotes and logs are kept. The cache key includes the completion-token cap; refused and
  incomplete replies stay in memory only. `src/media_quotes/ai/audit_client.py` shares the pinned
  client and strict JSON parser used by the two opt-in audits.
- **Database.** `db/engine.py` builds the engine; `db/repository.py` owns writes. Business rows use
  idempotent upserts. Audit events are appended once per unique event fingerprint, so a retry keeps
  earlier attempts instead of deleting them. Quote text and offsets are immutable. Confirmed
  obsolescence flags are never downgraded to hidden=false by an older backfill date.
- **Artifact locking.** `src/media_quotes/db/locking.py` serializes artifact writes with a
  PostgreSQL session advisory lock whenever `PERSIST_TO_POSTGRES=true`. Offline runs skip that lock,
  but pipeline publication and blob prune share a file lock under `<OUTPUT_DIR>/artifacts.lock`.
  The same advisory lock also serialises paid cache misses. Multi-host deployments need a shared
  blob volume; the legacy `MULTI_HOST` setting is unused. See
  [06 — What is left](06-whats-left.md#production-operations).
- **Files.** `src/media_quotes/processing/export.py` uses atomic replace for JSONL, audit and digest artifacts.
- **Artifact scoping.** Canonical daily paths belong to a complete `live_feed` run with no filter.
  Scoped runs write under `<artifact-root>/runs/<scope>/` and create no canonical digest manifest.
  Fixture replay keeps its own `fixtures/` tree.
- **Provenance.** `fixture`, `live_feed` and `manual_sample` travel with articles,
  quotes, exports, digests and review queues. Fixtures are never promoted to live evidence.
- **Graph.** `graph/` projects verified quotes into Neo4j with idempotent MERGE statements. With
  `SYNC_TO_NEO4J=true` a projection failure raises and fails the Dagster asset; with sync disabled
  no projection is attempted. Postgres remains authoritative.

## Data model

`migrations/schema.sql` is the single authoritative DDL file. It defines sources, pipeline_runs,
articles, quotes, quote_classifications, obsolescence_flags, digests, audit_events, gold_set_labels,
eval_runs, decision_cache and storage_partitions with their final columns and constraints.
`mq bootstrap` applies it idempotently and converts a pre-existing plain `audit_events` table into
monthly range partitions. Bootstrap and runtime audit writes provision missing current/future
partitions and safely move matching rows out of `DEFAULT`. There is no migration chain; rollback is
backup and restore. Alembic still
appears in the generated `requirements.txt` as a transitive dependency of Dagster; bootstrap does
not use it.

Character offsets, DOM path, content hashes, extractor versions, verification details, policy flags
and obsolescence evidence provide the audit trail. The strict JSONL export is optimised for LLM
context packs; it is not a second database.

## Config and secrets

`config.py` loads `.env` through pydantic-settings. Secrets are `SecretStr`, paths resolve against
the project root, and validators reject unpinned model snapshots and unknown modes.
`observability._redact` keeps sensitive keys out of logs; `license_reference` is audit evidence.
Observability is configured once per CLI invocation in `cli/app.py` and once when Dagster definitions
load in `orchestration.py`.

## Background work and dashboard

The current checkout exposes live collection through both the CLI and Dagster:

- `mq run --live`, `mq fetch --live` and live CLI backfills execute in the calling process and print
  a non-blocking recommendation to use Dagster.
- `dagster dev` starts the webserver **and** daemon. Runs launched from the UI are submitted to the
  daemon and can be inspected or terminated in **Runs**.
- `dagster asset materialize` is an in-process execution path. It does not become daemon-managed
  just because Dagster produced the run record.

Closing the Dagster browser tab does not stop the daemon or its schedules. Closing a terminal tab
does not reliably stop child processes or tasks launched by a background shell/agent service.
Schedules and the review sensor always default to stopped in code. `ENABLE_*` values are request
flags for `enable_automation.ps1`, not default-status overrides. The script loads `.env` before
checking them and starts only the daily schedule and review sensor when the matching switch is
supplied. Persisted Dagster state remains authoritative; check **Automation** before starting the
daemon.

For a UI-managed shutdown, terminate active or queued runs, stop schedules/sensor in **Automation**,
then press Ctrl+C in the `dagster dev` terminal. Direct CLI jobs must be interrupted in the terminal
or task service that owns them. See [05d — Operations](05d-operations.md#process-lifecycle).

The dashboard caches file reads, loads the latest audit once per render and executes only the
selected tab. It shows run metrics, digests, logs, coverage, review flags, registry rows, a read-only
JSONL quote browser and read-only Postgres counts. The Quotes tab loads the newest 500 governed
records and never shows article bodies; callers can pass `limit=None` for all records. It uses a
per-session lockout after five failed attempts for 15 minutes.

## Quality gate

`make check` (or `scripts/ci/check.ps1`) runs env-key, data, documentation and generated-requirements
checks; format and lint checks; strict `mypy` and `basedpyright`; both synthetic gold-set evaluations;
pytest with an 85% branch-coverage floor; a package build; and CLI smoke tests.
The pytest run includes integration tests: they use local Postgres/Neo4j when the `.env` opts in
and skip otherwise. CI also runs dedicated Postgres/Neo4j integration, Windows, and Docker
build/entrypoint-smoke jobs, plus gitleaks and `uv lock --check`.
Tests inject HTTP transports and fake LLM clients; unit tests need no network. Use
`mq preflight` to report optional-service readiness: config analysis first, then Docker/Compose and
service probes. OpenRouter is checked with a free `/models` request; `--llm-chat-probe` adds one tiny
paid completion. `--no-probe` makes the whole report config-only. The runnable developer commands
are in [05a — Basic run](05a-basic-run.md).

`mq audit quotes` is a paid shadow audit over `live_feed` blobs by default; `--source-id` limits it
to one registered source. `mq audit`, `mq digest`,
`mq export` and `mq maintenance restore-drill` accept `--provenance`; a reconstructed audit is labelled
`reconstructed=true`. Gold sets carry provenance and support `blob://` references, and `mq eval
--full` fails closed on fixture-only or unlabelled evidence.

## Known limits

- A complete 57-day local backfill exists, but no production deployment has proved ongoing
  completeness, rights sign-off or operational readiness.
- Live collection is not yet Dagster-only: direct CLI paths and in-process materialization remain,
  with soft guidance rather than a strict guard.
- Twelve of 26 active sources are enabled for collection (Reuters, BBC, Guardian, DW, Al Jazeera,
  Interfax-Ukraine, Kyiv Independent, The Hindu, The Indian Express, TASS, Xinhua and Global Times).
  Anadolu is archived only for approved gold-set evaluation, Yonhap is deleted, AP, Guardian Open
  Platform and NYT APIs are blocked with no licence reference, and Tier 4–5 (14 sources) remain
  disabled by operator choice. Route approval is not runtime health. Reuters returned HTTP 401 on
  2026-11-24; several other routes are stale or partial. The dated-sitemap walk and opt-in headful
  Playwright route are implemented; see [01 — Requirements](01-requirements.md#reuters-workaround).
- Obsolescence proposals need held-out human labels and a proven review SLA.
- Licence territory is metadata only. PDF extraction is not validated across production routes.

Open items are in [06 — What is left](06-whats-left.md); rationale is in
[07 — Decision log](07-decision-log.md).

## Load assumed

One operator at a CLI, one Dagster daemon, one shared Postgres and a few dashboard viewers. This is
not a multi-user web service.
