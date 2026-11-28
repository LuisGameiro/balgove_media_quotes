# 05a — Basic data run

Developer guide for the commands that turn a clean checkout into a report: `doctor`, `preflight`,
`run`, `audit`, `eval` and `logs`. For the full command list and settings, see
[05 — Command reference](05-command-reference.md).

## Install and sanity

```bash
uv python install 3.12
uv sync --frozen --all-extras
uv run python -m media_quotes doctor
uv run python -m media_quotes preflight --no-probe
```

`mq` and `python -m media_quotes` are the same entry point. `doctor` (alias `validate`) checks config,
registry and schema. `preflight` prints the config analysis first, then probes Docker/Compose, the
services and a free OpenRouter `/models` check; `--no-probe` keeps it config-only and
`--llm-chat-probe` adds one tiny paid completion. The paid chat probe belongs to `preflight`, not to
`audit quotes`.

## The basic run

Offline fixture replay is the default, so this block needs no network or database:

```bash
uv run python -m media_quotes doctor
uv run python -m media_quotes preflight --no-probe
uv run python -m media_quotes run --date 2026-11-23
uv run python -m media_quotes audit --date 2026-11-23
uv run python -m media_quotes eval --gold-set synthetic-v1
uv run python -m media_quotes eval --gold-set synthetic-v2
uv run python -m media_quotes logs --run-id <run-id>
```

`run` also accepts `--live` (official feeds first, no fixture fallback), `--from-blobs` (ingest pages
downloaded by `fetch`) and `--tier 1` (mandatory sources only). Live runs fetch at most
`LIVE_ARTICLE_LIMIT` articles per source, default 5. `--topic ID` selects a topic pack; `--date` always
uses `YYYY-MM-DD`. `audit --provenance` selects the report to read; fixture evaluation anchors its
14-day check to the gold set's labelled dates, while live/blob evaluation uses the reporting window.
`eval --full` fails closed without held-out human labels. Re-runs are idempotent. When Postgres
persistence is enabled, rerunning an evaluation for the same gold set, split, report date, and
contract version updates that evaluation row so a fixed failure does not remain stale.

The audit JSON's `events` array has one `topic_gate` event per article, with `article_url`,
`article_name`, `publication_date`, `topic_status`, `reasons`, `matched_terms` and `topic_score`.
Filter it for `uncertain` or `rejected` to review articles that did not pass the topic gate.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Pass. |
| `1` | Validation or threshold failure. |
| `2` | Partial success with disclosed gaps, for example mandatory-source coverage gaps from `run`. |
| `3` | Configuration or T0-gate error. |

Exit `2` from `mq run` is a completed report with disclosure, not a crash.

## Output paths

Canonical daily paths belong to a complete `live_feed` run or unfiltered archive backfill with no
filter. Every other run writes under a scoped `runs/<scope>/` tree and creates no canonical digest
manifest.

| Artifact | Fixtures (default) | Complete live run |
| --- | --- | --- |
| Digest | `var/output/digests/fixtures/YYYY-MM-DD.md` | `var/output/digests/YYYY-MM-DD.md` |
| Quotes | `var/output/quotes/fixtures/quotes-YYYY-MM-DD.jsonl` | `var/output/quotes/quotes-YYYY-MM-DD.jsonl` |
| Audit | `var/output/audit/fixtures/audit-YYYY-MM-DD.json` | `var/output/audit/audit-YYYY-MM-DD.json` |
| Logs | `var/output/logs/<run-id>.jsonl` | `var/output/logs/<run-id>.jsonl` |

Scoped runs (`--tier`, `--from-blobs`, `live_feed`, `manual_sample`) write under
`var/output/*/runs/<scope>/` instead. Per-source selection is a `backfill` or `fetch` flag, not a
`run` flag. `OUTPUT_DIR` changes the shared root; see
[05 — Command reference](05-command-reference.md#configuration).

## Next

Collect live articles in [05b — Collection](05b-collection.md), govern the records in
[05c — Governance](05c-governance.md), or set up services and automation in
[05d — Operations](05d-operations.md).
