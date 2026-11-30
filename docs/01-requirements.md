# 01 — Requirements and current status

[`Test_News.md`](Test_News.md) is the immutable assignment. This document maps it to the current
checkout. It does not amend the brief. Design choices are in [07 — Decision log](07-decision-log.md).

**Implemented** means the feature works in the stated mode. **Partial** means a material part is
missing, disabled or lacks real-source evidence.

## Traceability

Status comes first so the open items are easy to scan. Where a row is partial, the mechanism is
usually present and the remaining work is evidence, sign-off or deployment. The Reuters route is the
clearest example: a replacement retrieval path is built and documented below.

| ID      | Status                         | Brief requirement                                               | Current implementation                                                                                                                                                                                        |
| ------- | ------------------------------ | --------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FR-2.1  | Implemented in persistent mode | Auditable quote database and LLM-friendly storage               | Postgres schema, strict JSONL export, content hashes, offsets, audit events and optional Neo4j. Offline JSONL is a local replay store.                                                                        |
| FR-2.2  | Partial                        | Deterministic daily Reuters/BBC checks                          | Versioned topic rules, rights-gated adapters, exact-span verification and `mq run --live`; checked daily runs degrade with gaps when no relevant quotes exist, while archive/full backfills remain fail-closed. Workspace schedules are running; Reuters still has no daily feed and returns HTTP 401 on public pages. |
| FR-2.3a | Implemented                    | Extract and verify quote text and metadata                      | Exact-span verifier, attribution and junk checks, first-hand evidence and rights guard. Covers fixtures, blobs and live pages.                                                                                |
| FR-2.3b | Partial                        | Collect from 2026-10-01 onward                                  | `BACKFILL_START=2026-10-01`, bounded archive discovery and resumable partitions. A 57-day both-source backfill produced 1,200 quotes across all days with zero fatal discovery issues; direct cache-hit and duplicate-call counters now exist. Estimate accuracy remains open against the existing three metered runs; the operator decided not to fund another run. |
| FR-2.3c | Implemented                    | Select a historical period on request                           | `mq backfill --from ... --to ...` with a 365-day cap and `--source-id` filter; the Dagster `archive_backfill` asset runs the same service over a selected range in 5-day batches.                              |
| FR-2.3d | Partial                        | Onboard another source on request                               | `mq sources --action add --probe --live` scaffolds a blocked config and probes admission. Rights grants and first-hand sign-off stay manual.                                                                  |
| FR-2.4  | Partial                        | Daily 14-day digest with sections and inference                 | Deterministic renderer, six sections, obsolescence proposals and injectable inference. Text fields are capped and human review evidence is pending.                                                           |
| OUT-3   | Implemented — local HTTPS       | Dashboard and GitHub repository                                 | Tabbed Streamlit dashboard, read-only quote browser, structured logs, read-only Postgres counts, a configured remote and loopback-only Caddy HTTPS. Public reachability is not required by the operator.                         |
| Q-4     | Partial                        | Relevant, clean, accurate, auditable, fault-tolerant processing | Verification, coverage gaps, audit reports, gold-set evaluation and CI gates. Real-source completeness is unproven.                                                                                           |

## Reuters workaround

Reuters is mandatory and stays enabled behind T0, but its pages return HTTP 401 behind DataDome.
The archive path therefore does not use the public `sitemap.xml`; it walks the dated HTML sitemap
pages under `/sitemap/{ym}/{dd}/{part}/`. Links are filtered to the world, business and markets
prefixes, screened by compiled topic keywords before the full gate, and capped at 100 matches per
day. A day ends when a page adds no new article URL; a blocked page causes one retry on the next
part, and each day without a usable page records an explicit coverage gap. Live mode never
substitutes fixtures.

`mq backfill --source-id reuters --execute --live --browser` (or the `browser: true` option on the
Dagster `archive_backfill` asset) runs that walk through a persistent profile in Playwright's
bundled Chromium under `var/output/private/reuters-browser`, which is never
committed. Set it up once with `uv sync --frozen --all-extras --group render` followed by
`uv run playwright install chromium` (or `uv run python -m playwright install chromium`); there is no
system Chrome channel. The browser is **headful by default** so the site's own JavaScript can clear
the challenge: the fetcher does not inject scripts or solve the challenge itself. It retries HTTP
401/403 up to four times with short pauses, then reads the settled HTML. The URL host is still checked
against the registry, and a failed page raises rather than returning a substituted body.

This is a retrieval route, not a rights grant or a verification shortcut. A quote is published only
after exact-span verification and the rights guard, and provenance stays `live_feed`. The separate
`EXTRACTION_FALLBACK=rendered` path uses **headless** Chromium for JS-heavy pages; it is a different
feature and is not the Reuters route. See [03 — Sources and rights](03-sources.md) and
[05b — Collection](05b-collection.md#backfill).

## Quote metadata

| Brief field | Storage / export |
| --- | --- |
| Quote ID | `quotes.canonical_quote_id`, `ExportQuoteRecord.quote_id` |
| Quote text | `quotes.quote_text_raw` (export field `quote_text_original`), optional `quote_text_en` |
| Source ID and name | `sources.source_id`, `sources.source_name` |
| Publication date | `articles.publication_date` |
| Article name and link | `articles.title`, `articles.canonical_url` |
| Speaker | `quotes.speaker`, `quotes.speaker_resolved`, `ExportQuoteRecord.speaker` / `speaker_resolved`; a byline is not a speaker |
| Extraction date | `articles.processed_at`, `quotes.created_at` |
| Audit data | Byline, publication, language, source type, rights and licence reference, content hash, offsets, verification and obsolescence state |

Postgres is the system of record when `PERSIST_TO_POSTGRES=true`. The dated JSONL file is a
derived export in persistent mode and the only local quote store in offline replay mode.

## Deterministic and model boundaries

**Deterministic:** discovery, topic relevance, extraction, exact-span verification, section
assignment, deduplication, rights limits and Markdown selection. Quote text and metadata never come
from a model — a quote must match the stored article.

**Model boundary:** section summaries and optional translation, judging or obsolescence suggestions.
The default `local` provider is a labelled deterministic stand-in; live OpenRouter needs a pinned
model and Postgres caching.

## Digest contract

`var/output/digests/YYYY-MM-DD.md` covers the rolling 14-day window ending on the report date.
The title states the period. Quotes are grouped under War Intensity, International Support, Peace
Initiatives, Sanctions, Conflicting Parties’ Resources and Other / Cross-cutting. Each quote carries
verbatim text, source, publication, article name, date, byline when present and a canonical link.
Each non-empty section gets one or two sentences of inference.

Current limits: obsolescence flags wait for human review, and the default inference is not a live
model. A failed inference call inserts a fixed marker and an audit event
without dropping quotes or logs. “Original formatting” means verbatim quote text; HTML fragments
are not captured for text-only extraction, and the 10 MB fetch cap and bounded PDF support are
accepted operating limits. Licence territory is metadata only. See
[06 — What is left](06-whats-left.md).

## Acceptance targets

These are internal targets, not numbers from the brief. The brief asks for *all* material articles
and quotes; proving that needs labelled real-source evidence, which is still pending.

| Measure | Target | Evidence |
| --- | --- | --- |
| Article and quote recall | at least 0.90 | Synthetic v1/v2: 1.0; real-source completeness not verified |
| Exact span match | 100% | Synthetic v1/v2: 1.0; enforced floor remains 0.95 pending real-source calibration; see [CHK-03](07-decision-log.md#referenced-checks) |
| Metadata accuracy | at least 0.95 | Synthetic v1/v2: 1.0 |
| False quotes | 0 | Synthetic v1/v2: 0.0; fail-closed verifier remains enforced |
| Section accuracy | at least 0.90 | Synthetic v1/v2: 1.0 |
| Obsolete precision | at least 0.90 | Held-out human labels pending |
| Judge agreement | κ at least 0.70 | Deterministic stand-in agrees on synthetic labels; live calibration pending |
| Branch coverage | at least 85% | Enforced by the quality gate |

Key decisions: DEC-03 (gold-set targets), DEC-10 (licence limits), DEC-30 (canonical artifacts) and
DEC-35 (opt-in automation), all in [07 — Decision log](07-decision-log.md).

A real Tier-1 canary on 2026-11-24 collected two BBC `live_feed` quotes. A later 57-day both-source
backfill (2026-10-01…2026-11-26) produced 1,200 quotes across all 57 days with zero fatal discovery
issues, and real Reuters `live_feed` quotes were verified. This is evidence that collection works,
not proof of completeness; see `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`.

## Operating modes

- **Fixture replay** — default, no network or database writes, isolated artifacts.
- **Blob ingest** — `mq run --from-blobs` processes pages already downloaded by `mq fetch`.
- **Live collection** — `mq run --live` and `mq backfill ... --execute --live` prefer official feeds;
  No third-party discovery fallback is used and live mode never replays fixtures.
- **Persistent** — `PERSIST_TO_POSTGRES=true` writes business and audit rows.
- **Live inference** — `LLM_PROVIDER=openrouter` with a pinned model, key and persistence.

Canonical daily paths are reserved for a complete `live_feed` run with no filter. Partial runs write
under `<artifact-root>/runs/<scope>/` and create no canonical Postgres digest manifest.

Commands are in [05 — Command reference](05-command-reference.md); source policy is in
[03 — Sources and rights](03-sources.md).
