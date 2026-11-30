# Media Quotes Collection System

A rights-gated Python CLI that collects quotes from registered news sources, verifies them with
deterministic rules, and writes a daily Markdown digest, a strict JSONL export, an audit report and
correlated logs.

This repository is a take-home assignment. The brief is preserved verbatim in
[`docs/Test_News.md`](docs/Test_News.md) and is never edited;
[`docs/01-requirements.md`](docs/01-requirements.md) traces each requirement to the implementation.
The design stance is conservative: deterministic code decides what counts as a quote and where it
goes, while models only write section summaries and advisory suggestions. Live fetching, Postgres
writes and paid model calls are explicit opt-ins, so a clean checkout produces a complete,
repeatable report offline.

## Quick start

You need Git and [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs
Python 3.12 for you. Docker runs the local Postgres and optional Neo4j. Start Docker Desktop before
the service-backed commands.

```bash
uv python install 3.12
git clone https://github.com/LuisGameiro/balgove_media_quotes.git balgoveinnovations
cd balgoveinnovations
cp .env.example .env          # Windows: Copy-Item .env.example .env
# Edit .env and set POSTGRES_PASSWORD before running Docker Compose.
uv sync --frozen --all-extras
uv run python -m media_quotes doctor
uv run python -m media_quotes preflight
uv run python -m media_quotes run --date 2026-11-23
uv run python -m media_quotes audit --date 2026-11-23
```

This is a source-checkout-only project. An editable/source install (`uv sync` in a clone, as above)
provides the `mq` console script. Built wheels do not bundle the `data/` files, `migrations/` or
`.env`, which the CLI resolves relative to the checkout, and are not the supported runtime. Do not
install the built wheel as a standalone tool.
Copy only the command, not a pasted `PS C:\...>` prompt: PowerShell reads `PS` as `Get-Process` and the rest as arguments. Run the commands from the repository root.

`mq preflight` prints a config analysis first, then probes Docker/Compose, enabled services and
OpenRouter. It makes no paid calls unless you add `--llm-chat-probe`; use `--no-probe` for a
config-only report. Set `DASHBOARD_PASSWORD` and a separate `DASHBOARD_TOKEN_SECRET` in `.env` (or `st.secrets`) before starting the dashboard; it refuses to render without either. Exit code `2`
from `mq run` means disclosed coverage gaps, not a crash. By default everything is written under
`var/output/`, and `OUTPUT_DIR` moves that root.

## What a run produces

| Artifact | Offline fixtures (default) | Complete live run |
| --- | --- | --- |
| Digest | `var/output/digests/fixtures/YYYY-MM-DD.md` | `var/output/digests/YYYY-MM-DD.md` |
| Quotes | `var/output/quotes/fixtures/quotes-YYYY-MM-DD.jsonl` | `var/output/quotes/quotes-YYYY-MM-DD.jsonl` |
| Audit | `var/output/audit/fixtures/audit-YYYY-MM-DD.json` | `var/output/audit/audit-YYYY-MM-DD.json` |
| Logs | `var/output/logs/<run-id>.jsonl` | `var/output/logs/<run-id>.jsonl` |
| Raw pages | `data/fixtures/` (read-only) | `var/output/raw/<source-id>/<sha>.html` |

Scoped runs (`--tier`, `--from-blobs`, `live_feed`, `manual_sample`) write under
`var/output/*/runs/<scope>/` instead of the canonical paths. Per-source selection is a `backfill` or
`fetch` flag, not a `run` flag.

## Design decisions at a glance

- **Deterministic core.** Discovery, topic relevance, extraction, exact-span verification, section
  assignment and deduplication are rules, not prompts. See [02 — Architecture](docs/02-architecture.md).
- **Rights before retrieval.** 23 of 26 active registered sources carry a licence reference; AP,
  Guardian Open Platform and NYT APIs are blocked as unlicensed with no licence reference. All 12
  Tier 1–3 sources are enabled. Anadolu is archived only for approved gold-set evaluation and Yonhap
  is deleted. The T0 gate runs at the HTTP boundary. See [03 — Sources and rights](docs/03-sources.md).
- **Provenance travels with the data.** `fixture`, `live_feed` and `manual_sample` tag
  articles, quotes, exports, digests and review queues; fixtures are never promoted to live evidence.
- **Auditable by construction.** Content hashes, character offsets, audit events replaced per run on
  retry, strict JSONL and the consolidated `migrations/schema.sql` make each quote traceable to a
  page and a rule.
- **Canonical versus scoped.** A complete, unfiltered `live_feed` run owns the daily paths; partial
  runs are tagged and filed under `runs/<scope>/` so they cannot masquerade as a full run.
- **Safe defaults.** Fixture replay, local inference, no database writes and no paid calls unless
  explicitly requested. Schedules and the review sensor are off by default in code; local
  environment values or persisted Dagster state can override that.

## Modes

| Mode | Command | Network | Database |
| --- | --- | --- | --- |
| Fixture replay | `mq run --date D` | no | no |
| Blob ingest | `mq run --date D --from-blobs` | no | optional |
| Live collection | `mq run --date D --live` | official feeds first | optional |
| Backfill | `mq backfill ... --execute --live` | registered archives | optional |
| Persistent | set `PERSIST_TO_POSTGRES=true` | as above | Postgres |

Live mode never falls back to fixtures. See [Sources and rights](docs/03-sources.md).

## Common tasks

```bash
# Dashboard
uv run streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1

# Postgres (optional)
# Set POSTGRES_PASSWORD in .env first; set NEO4J_PASSWORD too when using the graph profile.
docker compose up -d --wait
uv run python -m media_quotes bootstrap
uv run python -m media_quotes run --date 2026-11-23 --live

# Live fetch, then ingest the downloaded pages
uv run python -m media_quotes fetch --source-id bbc --live
uv run python -m media_quotes run --date 2026-11-23 --from-blobs

# Backfill an estimated range, then execute a real archive backfill
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50 --execute --live

# Registry and topics
uv run python -m media_quotes sources --action list
uv run python -m media_quotes topics --action list

## Dagster and live collection

Live collection currently has two launch paths: direct CLI commands and Dagster. The CLI path runs
in the calling process, and `dagster asset materialize` also executes in-process. Closing a
terminal tab or the Dagster browser UI is therefore not a reliable way to stop that work.

For centralized run history, concurrency and cancellation, start the local UI and daemon:

```powershell
.\scripts\ops\run_dagster.ps1
```

Then materialize `daily_quotes_digest` or `archive_backfill` from **Assets** in the UI. UI launches
are submitted to the Dagster daemon; **Runs** is the control surface for logs and termination.

The Streamlit dashboard has a read-only **Dagster** tab showing active runs, schedule/sensor status
and recent run history. Its controls are disabled by default; set
`DASHBOARD_ALLOW_DAGSTER_MUTATIONS=true` and keep the Dagster webserver running to enable
terminate and start/stop buttons. Each action needs a typed run id or automation name and is
appended to `var/output/audit/dashboard-actions.jsonl`. There is no "run now" button; live runs and
backfills stay in the Dagster UI.

`var/backfill.yaml` is a gitignored local file and may differ from documentation examples. Keep
`execute: false` for a network-free plan and set it to `true` only for an intentional run. The
config needs `max_cost`, a `start`/`end` range and a `source_ids` list. `retry_empty: true` re-enters
days recorded as empty; `retry_partial: true` re-enters days with disclosed gaps. `browser: true`
enables the Reuters headful session in Playwright's bundled Chromium (no system Chrome channel). Set that up once with
`uv sync --frozen --all-extras --group render` followed by `uv run playwright install chromium`.
See [05b — Collection](docs/05b-collection.md#dagster-batch-backfill) for the full YAML and caveats.

Without `--live`, `--execute` only replays local fixture/blob pages; registered archives need
`--live`. `--max-cost` checks a flat local estimate; it does not cap provider spend.

Schedules and the review sensor always default to stopped in code. `ENABLE_*` flags do not change
that default; they are request flags for `enable_automation.ps1`. The script loads `.env` before
checking them, so `.env` values can replace exported process values. It starts only
`daily_digest_schedule` and `review_queue_sla_sensor` when the matching switch is supplied; start
tier and blob-prune schedules in **Automation** or the CLI. Persisted Dagster state is authoritative,
so check `mq dagster` and **Automation** before starting the daemon. See
[Dagster automation](docs/05d-operations.md#dagster-automation).

Live collection is not yet Dagster-only: direct CLI live commands and in-process materialization
remain available. The migration to a UI-only live control plane is tracked in
[06 — What is left](docs/06-whats-left.md).

## Live model (optional)

Keep `LLM_PROVIDER=local` for deterministic, free summaries. Live inference needs a pinned model,
a key and Postgres caching:

```dotenv
LLM_PROVIDER=openrouter
LLM_MODEL_SNAPSHOT=openai/gpt-4o-mini-2024-07-18
OPENROUTER_API_KEY=your-key
PERSIST_TO_POSTGRES=true
```

Models can write section summaries and optional translation, judge or obsolescence suggestions.
They never choose quotes, verify them or bypass the source gate. See
[Configuration](docs/05-command-reference.md#configuration) for every setting.

Paid calls are metered. The cache key includes the model, prompt, schema, input and completion-token
cap, so changing `OPENROUTER_MAX_COMPLETION_TOKENS` cannot reuse a stale answer. Refused or
incomplete replies are held in memory for the life of that client, not written to Postgres:
a later run can retry them, and one bad reply cannot poison a key forever. With persistence on,
the cache miss, provider call and cache write share the Postgres advisory lock, so concurrent
CLI and Dagster jobs cannot bill twice for one decision. Audit and preflight chat probes use the
same call meter as backfill; `--max-cost` is still an estimate, not a dollar cap.

## Status, honestly

- 12 of 26 active registered sources are enabled (Reuters, BBC, Guardian, DW, Al Jazeera,
  Interfax-Ukraine, Kyiv Independent, The Hindu, The Indian Express, TASS, Xinhua and Global Times);
  AP plus Tier 4–5 remain disabled. Daily discovery uses BBC's RSS feed; Reuters has no daily feed.
  Enabling a source does not guarantee its route works — Xinhua still has a known access gap.
- A plain HTTP client still gets HTTP 401 from Reuters behind DataDome. The opt-in `--browser`
  route runs a real headful bundled-Chromium session and collected real Reuters quotes in bounded
  backfills; blocked pages remain disclosed gaps. BBC backfill uses its archive sitemap index.
- A 57-day local BBC + Reuters backfill (2026-10-01 through 2026-11-26) completed with 1,200
  quotes, 429 gaps and no fatal discovery issues. This is point-in-time workspace evidence, not
  proof of production completeness or legal sign-off.
- Live collection is not yet Dagster-only. Direct CLI live commands and in-process
  `dagster asset materialize` remain available; the UI/daemon path is the preferred control plane.
- The full-window run exposed a Chrome profile lock when a separate metered run overlapped it.
  Do not overlap browser-backed backfills using the same Reuters profile.
- Default inference is a labelled deterministic stand-in, not a frontier model.
- Evidence includes real Reuters `live_feed` quotes, the 57-day local backfill and a 2026-11-24
  Tier-1 canary with BBC. These prove the collection paths work, not that completeness targets
  are met.
- Translation to English is a separate right and is not confirmed for Reuters or BBC.

Open work is in [06 — What is left](docs/06-whats-left.md); rationale is in
[07 — Decision log](docs/07-decision-log.md).

## Documentation tour

Start at [the developer documentation](docs/README.md), then read
[01 — Requirements](docs/01-requirements.md), [02 — Architecture](docs/02-architecture.md) and
[03 — Sources](docs/03-sources.md). The [command reference](docs/05-command-reference.md) links to
four concern guides — [basic run](docs/05a-basic-run.md), [collection](docs/05b-collection.md),
[governance](docs/05c-governance.md) and [operations](docs/05d-operations.md). Use
[04 — Repository structure](docs/04-repository-structure.md) when looking for a file.
