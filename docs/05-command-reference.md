# 05 — Command reference

The entry point is `mq` (or `python -m media_quotes`). Run `mq <command> --help` for exact flags.
This page is an index; developers should follow the concern guides linked below.

## Commands

Commands expose only the flags they consume. Legacy spellings such as `validate`, `audit-quotes`,
`audit-data`, `review`, `blob-prune`, `purge-fixtures`, `retention` and `restore-drill` still work
through hidden aliases.

| Command | Flags | Purpose |
| --- | --- | --- |
| `doctor` | none | Validate config, registry, schema and derived data; print T0 state and version manifest |
| `preflight` | `--no-probe`, `--llm-chat-probe` | Report config readiness, then optionally probe Docker, services and OpenRouter |
| `bootstrap` | `--allow-legacy-retag` | Apply `migrations/schema.sql` and sync the source registry; legacy provenance retagging is opt-in |
| `run` | `--dry-run`, `--date`, `--topic`, `--run-id`, `--verbose`, `--from-blobs`, `--live`, `--tier`, `--inference` | Daily collection, verification, digest, audit and logs |
| `fetch` | `--date`, `--topic`, `--source-id`, `--limit`, `--live` | Rights-gated feed discovery into blobs; plan unless `--live` |
| `audit run` | `--date`, `--topic`, `--run-id`, `--out`, `--provenance` | Generate or read the deterministic T0/coverage report |
| `audit quotes` | `--date`, `--topic`, `--limit`, `--max-cost`, `--execute`, `--provenance`, `--source-id` | Paid shadow audit of potentially missed quotes |
| `audit data` | `--date`, `--topic`, `--limit`, `--max-cost`, `--execute`, `--apply`, `--provenance`, `--source-id` | Audit stored quote/speaker data; apply only validated speakers |
| `logs` | `--run-id`, `--trace-id` | Inspect correlated structured logs |
| `eval` | `--date`, `--gold-set`, `--split`, `--full` | Gold-set metrics; `--full` fails closed without held-out evidence |
| `sources` | `--action`, `--tier`, `--rights-status`, `--source-id`, `--name`, `--homepage-url`, `--feed-url`, `--language`, `--country-region`, `--probe`, `--live`, `--max-cost`, `--topic` | List, add, sync, probe or backfill source configs |
| `topics` | `--action`, `--topic`, `--name`, `--description` | List, show or scaffold topic packs |
| `version` | none | Print the version manifest |
| `backfill` | `--from`, `--to`, `--max-cost`, `--source-id`, `--execute`, `--from-blobs`, `--live`, `--retry-empty`, `--retry-partial`, `--browser`, `--inference`, `--allow-paid`, `--max-calls`, `--dry-run`, `--topic` | Bounded historical replay over a date range |
| `digest` | `--date`, `--topic`, `--out`, `--provenance` | Regenerate Markdown from a local quote store |
| `export` | `--date`, `--topic`, `--out`, `--provenance`, `--from-db`, `--context`, `--max-tokens` | Write JSONL or a bounded context pack |
| `dashboard` | none | Print Streamlit launch guidance; does not start Streamlit |
| `dagster` | none | Print Dagster guidance; does not start Dagster |
| `maintenance review` | `--action`, `--quote-id`, `--verdict`, `--reason-code`, `--provenance` | List, seed or decide obsolescence flags |
| `maintenance prune` | `--tombstones`, `--execute`, `--dry-run`, `--ack-no-references` | Plan or execute tombstone-gated blob deletion |
| `maintenance purge-fixtures` | `--execute`, `--dry-run` | Plan or execute irreversible fixture-row deletion |
| `maintenance retention` | none | Print observed-month retention and lock-readiness plan |
| `maintenance restore-drill` | `--date`, `--topic`, `--provenance`, `--reference`, `--from-db` | Compare exports, or verify reference IDs/content hashes from Postgres |
| `maintenance reverify` | `--execute` | Re-verify local exports against stored evidence; dry-run by default, quarantine failures |
| `batch` | `--requests`, `--max-cost`, `--execute`, `--status`, `--apply` | OpenRouter batch plan, submit, status and apply |
| `graph init` | none | Apply Neo4j constraints and indexes |
| `graph status` | none | Check Neo4j connectivity and counts |
| `graph sync` | `--date`, `--topic`, `--from-db`, `--include-fixtures` | Project local JSONL or Postgres quotes into Neo4j; fixture records from either source require `--include-fixtures` |
| `graph lineage` | `--quote-id` | Show a quote's supersession chain |
| `graph speaker` | `--name`, `--topic` | Show quotes by speaker over time |
| `graph divergence` | `--section`, `--topic` | Show tier and regional distribution |
| `graph context` | `--section`, `--max-tokens`, `--limit`, `--topic` | Generate a bounded GraphRAG context pack |
## Basic data run

The shortest path from a clean checkout to a report — offline, with no services required. Copy this
block as-is from the repository root:

```bash
uv run python -m media_quotes doctor
uv run python -m media_quotes preflight --no-probe
uv run python -m media_quotes run --date 2026-11-23
uv run python -m media_quotes audit --date 2026-11-23
```

| Concern | Guide |
| --- | --- |
| Basic run, exit codes, output paths | [05a — Basic run](05a-basic-run.md) |
| Collection, sources, backfill, quote audit | [05b — Collection](05b-collection.md) |
| Review, retention, restore, blobs, graph | [05c — Governance](05c-governance.md) |
| Bootstrap, Dagster, dashboard, topics, version, batch | [05d — Operations](05d-operations.md) |

For Dagster automation, see [05d — Operations](05d-operations.md#dagster-automation).

## Command behaviour

Commands expose only the flags they consume; there is no global flag set. Every command is offline
unless it is explicitly live; use `--inference offline` on `run` and `backfill` to force local
inference.

Exit codes: `0` pass, `1` validation or threshold failure, `2` partial success with disclosed gaps,
`3` configuration or T0-gate error. Re-runs are idempotent.

`run` replays fixtures by default. `--from-blobs` uses pages downloaded by `fetch`; `--live`
collects from official feeds only, never uses fixtures, and discloses days with no reachable feed.
Canonical daily paths belong to a complete `live_feed` run with no filter; other runs write under
`runs/<scope>/`. `backfill` is capped at 365 days, needs `--max-cost`, which is a flat
estimated-cost ceiling, not a provider spend cap. There is no `--force`.

`run` and `backfill` share `--inference offline|env`: `offline` forces local inference for that
one run, `env` uses the configured provider (`run` defaults to `env`, `backfill` to `offline`).
Paid backfill requires `--allow-paid --max-calls N`; the call meter is a hard stop, counts real
provider calls (cache hits are refunded), writes the total to the manifest as `paid_calls`, and
marks skipped days when the cap is reached. `--max-cost` remains an estimate only; for a real
spend ceiling also set a limit on the OpenRouter key. Audit commands and `preflight --llm-chat-probe`
now join the same call meter, capped at `--limit` calls for audits and one call for the probe.
`OPENROUTER_MAX_COMPLETION_TOKENS` is part of each cache key; refused or incomplete replies are
held in memory only, so an operator can retry them with a new cap. With Postgres enabled, the
cache miss, provider call and cache write run under the shared advisory lock.

`maintenance purge-fixtures --execute` deletes Postgres rows first and then graph nodes; a graph
failure is a partial failure, not a rolled-back purge.

## Configuration

Copy [`.env.example`](../.env.example) to `.env`. Common settings:

| Setting | Default | Meaning |
| --- | --- | --- |
| `POSTGRES_USER`, `POSTGRES_DB` | `news` | Compose database identity |
| `POSTGRES_PASSWORD` | empty; set in `.env` | Required when persistence is enabled unless an explicit `DATABASE_URL` is supplied |
| `POSTGRES_HOST`, `POSTGRES_PORT` | `127.0.0.1`, `5432` | Host and port used by the derived `DATABASE_URL` |
| `POSTGRES_CONNECT_TIMEOUT` | `10` | Connection timeout in seconds |
| `POSTGRES_STATEMENT_TIMEOUT_MS` | `30000` | Runtime statement timeout; bootstrap DDL disables it |
| `POSTGRES_POOL_SIZE`, `POSTGRES_POOL_MAX_OVERFLOW` | `5`, `10` | SQLAlchemy pool bounds for Postgres |
| `PERSIST_TO_POSTGRES` | `false` | Enable database writes |
| `MULTI_HOST` | `false` | Legacy setting, currently unused; artifact locking is controlled by `PERSIST_TO_POSTGRES=true` |
| `DAGSTER_DATABASE_URL` | empty | Separate Postgres database for Dagster instance storage; keep the credential in `.env` |
| `SYNC_TO_NEO4J` | `false` | Enable the derived graph projection (needs `docker compose --profile graph up -d`) |
| `NEO4J_URI` | `bolt://127.0.0.1:7687` | Neo4j Bolt URI |
| `NEO4J_USER` | `neo4j` | Neo4j user |
| `NEO4J_PASSWORD` | empty; required when `SYNC_TO_NEO4J=true` | Neo4j password |
| `NEO4J_MAX_CONNECTION_POOL_SIZE` | `50` | Bolt connection pool bound |
| `NEO4J_CONNECTION_ACQUISITION_TIMEOUT` | `30` | Seconds to wait for a pooled connection |
| `NEO4J_CONNECTION_TIMEOUT` | `10` | Bolt connection timeout |
| `NEO4J_DATABASE` | `neo4j` | Target database |
| `OUTPUT_DIR` | `var/output` | Shared generated-output root |
| `ACTIVE_TOPIC` | `ukraine-war` | Active topic pack |
| `LLM_PROVIDER` | `local` | `local` or `openrouter` |
| `LLM_MODEL_SNAPSHOT` | empty | Pinned model; required for OpenRouter |
| `OPENROUTER_API_KEY` | empty | Required for live inference and batch work |
| `OPENROUTER_MAX_COMPLETION_TOKENS` | `4000` | Completion budget; reasoning models need room to emit final JSON |
| `TRANSLATION_MODE` | `off` | `off`, `detect_only`, `translate` |
| `AI_JUDGE_MODE` | `off` | `off`, `shadow`, `advisory`, `decision` |
| `DASHBOARD_PASSWORD` | empty | Required to view the dashboard |
| `DASHBOARD_TOKEN_SECRET` | empty | Required separate signing key for 7-day dashboard remember-me cookies |
| `EXTRACTION_FALLBACK` | `off` | `off`, `static`, `rendered` (needs the `render` group and Playwright's bundled Chromium; see [05b — Collection](05b-collection.md#backfill)) |
| `FETCH_*` | see `.env.example` | Timeout, rate, byte and connection limits |
| `LIVE_ARTICLE_LIMIT` | `5` | Maximum articles fetched per source in a live run |
| `ENABLE_TIER1_SCHEDULES` | `false` | Legacy-named request flag; `enable_automation.ps1` uses it for `daily_digest_schedule`, not tier schedules, and it never changes code defaults |
| `ENABLE_REVIEW_SLA_SENSOR` | `false` | Request flag for `enable_automation.ps1` to start `review_queue_sla_sensor`; it never changes code defaults |

An explicit `DATABASE_URL` still overrides the derived one. Set `POSTGRES_PASSWORD` (and
`NEO4J_PASSWORD` before enabling the graph) before the first `docker compose up`: the named volumes
keep the credentials they were created with. Persistence rejects the unconfigured default
`news:news` local URL; supply a password or explicit `DATABASE_URL`. `REPORT_DATE` defaults to today, `BACKFILL_START` is
2026-10-01, and the report window is 14 days. Translation also needs route-level
`translation_rights_confirmed=true`. Le Monde, Ukrainska Pravda, Suspilne and RIA have that approval;
Reuters, BBC and the remaining routes do not. `TRANSLATION_MODE=off` remains the default. Never
commit a real key.

## Scripts

The canonical script inventory, flags, defaults and side effects live in
[`scripts/README.md`](../scripts/README.md). It covers CI, operator workflows, focused diagnostics,
generators, one-off migrations, deliverable packaging and machine setup.

Remaining work is in [06 — What is left](06-whats-left.md).
