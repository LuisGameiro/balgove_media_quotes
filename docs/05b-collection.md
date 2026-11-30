# 05b — Collection

Developer guide for acquiring articles: `fetch`, the `sources` actions, `backfill` and
`audit quotes`. The offline run and output paths are in [05a — Basic run](05a-basic-run.md).

## Fetch

`fetch` downloads a rights-cleared source's feed into blobs. It is a dry run by default; `--live`
actually downloads, `--source-id` is required and `--limit` defaults to 2.

```bash
uv run python -m media_quotes fetch --source-id bbc --live
uv run python -m media_quotes run --date 2026-11-23 --from-blobs
```

This CLI path currently executes in the calling process. It is not supervised by the Dagster
daemon; interrupt it in the terminal or background-task service that launched it. Live CLI commands
print a non-blocking recommendation to use Dagster, but they continue to run.

The gate is enforced at the HTTP boundary: HTTPS-only host allowlists, DNS-pinned IPs, a 10 MB byte
cap and token-bucket spacing. A probe grants no rights; see [03 — Sources](03-sources.md).

## Sources

`sources` reports registry rows and T0 state. Actions are `list`, `add`, `sync-csv`, `probe` and
`backfill`.

| Action | Purpose |
| --- | --- |
| `list` | Show registry rows; filter with `--tier` or `--rights-status`. |
| `add` | Scaffold a row with `--source-id`, `--name`, `--homepage-url`, `--feed-url`, `--language` and `--country-region`; `--probe --live` probes after scaffolding. |
| `sync-csv` | Regenerate the generated `sources.csv` mirror from the authoritative JSON configs. |
| `probe` | Admission probe for one `--source-id`; add `--live` to make network calls. Grants no rights. |
| `backfill` | Backfill a usable source from `BACKFILL_START` to the report date; accepts `--max-cost`. |

```bash
uv run python -m media_quotes sources --action list
uv run python -m media_quotes sources --action probe --source-id bbc --live
```

## Backfill

Estimate first, then execute. A real archive replay needs `--live`; without it `--execute` only
replays local fixture/blob pages. `--source-id` is repeatable, `--max-cost` is a required flat local
estimate ceiling (not a provider spend cap), and the window is capped at 365 days. There is no
`--force`.

```bash
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 --max-cost 50 --source-id bbc --execute --live
```

`--from-blobs` ingests downloaded pages instead of fixtures during `--execute`. `--retry-empty`
re-enters days previously recorded as empty; `--retry-partial` re-enters days that produced quotes
but still have disclosed gaps.

`--browser` is an opt-in for the Reuters brute route: discovery and article fetches run in a real
headful session in Playwright's bundled Chromium (no system Chrome channel) so the site's own
JavaScript resolves its bot check. Install it once with `uv sync --frozen --all-extras --group render`
followed by `uv run playwright install chromium` (or `uv run python -m playwright install chromium`).
It applies only to Reuters; other sources keep the normal T0-gated HTTP path. The full route is
described in [01 — Requirements](01-requirements.md#reuters-workaround). Use `--retry-partial` to
re-enter blocked or incomplete days that a previous run recorded with gaps:

```bash
uv sync --frozen --all-extras --group render
uv run playwright install chromium
uv run python -m media_quotes backfill --from 2026-10-01 --to 2026-10-02 \
  --source-id reuters --max-cost 50 --execute --live --browser --retry-partial
```

Backfill forces local inference by default, so a paid provider in `.env` does not affect it. Use
`--inference env` to keep the configured provider for one run, and `--allow-paid --max-calls N`
to permit it with a hard call cap:

```bash
uv run python -m media_quotes backfill --from 2026-11-18 --to 2026-11-20 \
  --max-cost 50 --execute --live --inference env --allow-paid --max-calls 200
```

The manifest records actual `paid_calls`; when the cap is hit the remaining days are marked
`skipped`. `mq run` accepts the same `--inference` flag, defaulting to `env`.

### Dagster batch backfill

For a long range, launch the same archive runner from Dagster. The `archive_backfill` asset takes a
date range and walks it in **batches of five days** (configurable) with the same resumable-manifest
mechanism as `mq backfill`: finished batches are skipped on a re-run. Keep `batch_days` and the
launching tool stable for one backfill — the manifest is keyed per batch range, so switching between
the CLI and Dagster, or changing `batch_days`, starts fresh manifests and re-fetches.

`var/backfill.yaml` is local and gitignored; the current workspace file may differ from this example.
A BBC + Reuters plan has this shape — edit `start` and `end` for your window before running:

```yaml
ops:
  archive_backfill:
    config:
      execute: true
      max_cost: 50
      batch_days: 5
      start: "2026-10-01"
      end: "2026-10-31"
      topic_id: ukraine-war
      source_ids: [bbc, reuters]
      browser: true
      retry_empty: true
      retry_partial: true
      inference: offline
```

Then start the backfill. Set `DAGSTER_HOME` first so the queued coordinator and its concurrency
limits in `var/dagster/dagster.yaml` are actually used (without it Dagster runs on a throwaway
instance with no limits):

```powershell
$env:DAGSTER_HOME = (Join-Path (Get-Location) "var\dagster")
New-Item -ItemType Directory -Force -Path $env:DAGSTER_HOME | Out-Null
uv run dagster asset materialize -m media_quotes.orchestration --select archive_backfill -c var/backfill.yaml
```

**Current process boundary:** the command above executes in the calling process. It is useful for
local plans and offline work, but it is not supervised by a running `dagster dev` daemon. Closing
the Dagster browser UI or another terminal does not cancel it.

For daemon-managed live execution, start `scripts\ops\run_dagster.ps1`, open **Assets →
archive_backfill → Materialize**, supply the same config and use **Runs** to inspect or terminate
the work. Live collection is not yet UI-only; the CLI and in-process paths remain available.

Use the absolute `DAGSTER_HOME` even from the repository root: a relative value breaks when the
process starts elsewhere, and Dagster's SQLite event log then fails with "unable to open database
file".

The same config works in the UI: `uv run dagster dev -m media_quotes.orchestration`, then Assets →
`archive_backfill` → **Materialize with config**.

`browser: true` applies only to Reuters; BBC and every other source keep the normal T0-gated HTTP
path. Reuters uses a headful session in Playwright's bundled Chromium with a persistent profile so
the site's own JavaScript can clear its bot check; set it up with
`uv sync --frozen --all-extras --group render` then `uv run playwright install chromium`.
Do not overlap two browser-backed backfills: the 2026-11-27 full-window run hit a persistent-profile
lock when a separate metered run was active.
A blocked Reuters **page** (401/404, empty or off-topic) is recorded as a per-day gap in the batch
manifest — not as a coverage gap. Only source-wide discovery breakdowns (host/URL rejected, whole
source failed, sitemap budget truncated) fail the batch so an incomplete backfill cannot look
finished. Set `accept_source_gaps: true` to keep running while those failures stay in the manifest;
each affected batch reports a `discovery_issues` count in the Dagster metadata. Combine it with
`retry_partial: true` and rerun the same config later to re-enter days recorded with gaps; use
`retry_empty: true` for empty days. Set
`execute: false` for a network-free plan first with the same command. See
[03 — Sources](03-sources.md#collection-strategy-at-a-glance) for why BBC uses RSS + an archive index
and Reuters uses a browser-driven dated sitemap walk.

`execute: false` is the default: it logs the batch plan and an estimate, makes no network calls and
does not need `max_cost`. `start`/`end` default to `BACKFILL_START` and the report date; an empty
`source_ids` means all usable sources. `inference: env` keeps the configured provider but does not
authorise paid calls by itself. Set `allow_paid: true` and a positive `max_calls` to permit paid
inference with a hard call cap; without both, the asset fails closed on a paid provider. Batches run
sequentially and the `work=archive_backfill` tag in `var/dagster/dagster.yaml` caps the job at one
run at a time. `retry_empty` and `retry_partial` mean the same as on the CLI, and the 365-day cap
still applies. A batch with `skipped` days fails the asset so an incomplete range cannot look finished;
Dagster's one retry re-enters the range and completed batches are no-ops.

## Scaling sources and topics

- Add a source in `data/sources/*.json` and a route in `data/source_topic_routes.csv`; never in
  `orchestration.py`. One backfill per `(topic, source-set)` keeps manifests distinct.
- Estimate first, then run a two- or three-day canary, then widen the range. Check batch gaps and
  the audit before widening.
- Reads stay bounded by the route's `max_articles_per_day`, `archive_article_limit`, the shared
  token bucket, `archive_fetch_concurrency` and the Dagster tag limit; paid inference stays opt-in
  with `max_calls`.
- Re-run to resume: completed batches are no-ops. `retry_empty` re-enters empty days and
  `retry_partial` re-enters days with disclosed gaps. Never delete a manifest to force a replay.
- The T0 gate, quote word/attribution limits and coverage-gap disclosure still decide correctness;
  fixture records are never promoted to live evidence.

## Audit quotes

`audit quotes` is a paid shadow audit over `live_feed` blobs for quotes the deterministic rules may
have missed. It plans by default; `--execute` makes charged calls and requires `--max-cost`.
`--source-id` limits it to one registered source and `--provenance` changes the provenance read
(default `live_feed`). The `--llm-chat-probe` flag is for `preflight` only, not for this command.

```bash
uv run python -m media_quotes audit quotes --source-id bbc
uv run python -m media_quotes audit quotes --source-id bbc --execute --max-cost 10
```

### Data audit (opt-in)

`audit data` is a separate, paid audit of stored quotes. The model sees the article text and the
quotes already recorded; it may propose a speaker and report coded gaps, but it never supplies a
quote for publication. Plan by default; `--execute` needs `--max-cost`, and `--apply` writes only
deterministically validated speakers to Postgres (exports regenerate with `mq run`):

```bash
uv run python -m media_quotes audit data --date 2026-11-23 --max-cost 10
uv run python -m media_quotes audit data --date 2026-11-23 --max-cost 10 --execute
uv run python -m media_quotes audit data --date 2026-11-23 --max-cost 10 --execute --apply
```

A proposal is accepted only when the name appears in the article next to the stored quote, passes
the deterministic name policy and is not the byline. Every rejection is reported with a reason.
This command is never part of `mq run` or a Dagster schedule.

## Per-source proof

```bash
uv run python -m scripts.source_proof
uv run python -m scripts.source_proof --live --limit 5
```

`bbc_coverage` reconciles an existing BBC backfill without external HTTP calls. Normal mode reads
local artifacts and Postgres; `--self-check` is parser-only. It writes
`var/output/audit/bbc-coverage-report.json` and exits `2` when fetch failures, uncertain relevance
decisions or accepted articles remain unresolved:

```bash
uv run python -m scripts.diagnostics.bbc_coverage --self-check
uv run python -m scripts.diagnostics.bbc_coverage --to 2026-11-27
```

The diagnostics live in `scripts/diagnostics/source_proof.py`; `scripts/source_proof.py` and
`scripts/test_scraper.py` are compatibility shims. These probes reveal route health, not rights.

## Next

See [05c — Governance](05c-governance.md) for review and retention and
[05d — Operations](05d-operations.md) for services and automation.
