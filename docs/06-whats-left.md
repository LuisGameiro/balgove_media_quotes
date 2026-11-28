# 06 — What is left

Open work first, grouped by the requirement it limits. The completed section records milestones, not
a checklist to maintain.

## Open work

Operator decisions are tracked separately in [09 — Review required](09-review-required.md); technical
work below should not silently resolve them.

### FR-2.2 — daily source checks

- Enable the daily and six-hour Tier-1 Dagster schedules deliberately in the target environment:
  export the process flags and use `-EnableSchedules` or start them in the UI; check persisted
  state first. See [Dagster automation](05d-operations.md#dagster-automation).
- Prove Reuters and BBC are checked on every required day; record failures as coverage gaps. The
  latest 12:00 UTC Tier-1 Dagster run (`e7e1b0a4`) failed with zero quotes: Reuters has no daily feed
  but was still sent into feed-host validation, while BBC's feed returned 25 valid general-news
  items and zero Ukraine-relevant headlines. Fix the feedless-source bug and resolve the
  checked-but-zero-quotes policy in RV-21 before proving the 18:00 UTC run succeeds.
- Reuters archive backfill walks the dated HTML sitemap pages only (2026-11-26), with a compiled
  keyword prefilter, one retry after a blocked page and a 100-article daily cap. The opt-in headful
  Playwright browser route collected real Reuters quotes in a live run, but DataDome still blocks
  some article pages intermittently and the strict topic gate rejects many fetched articles. Supply
  a licensed Reuters endpoint or authorised samples for fully reliable coverage.
- Clear AP's 401 and complete its rights review before enabling it; provide a Guardian API key and licensed NYT full-text route.
- Twelve Tier 1–3 sources are enabled. AP remains Tier 5 and Tier 4 remains disabled. Anadolu is
  retired from active collection and archived only for approved gold-set evaluation; Yonhap is
  deleted. The historical 2026-11-27..28 canary produced 20 quotes from 334 discovered / 328 fetched
  articles, with 63 gaps: Kyiv Independent 8, The Hindu 6, The Indian Express 6, Anadolu 0 and Yonhap
  0. Fix the remaining enabled-source gaps before widening the canary; see
  [Other sources and languages](03-sources.md#other-sources-and-languages).
- Translation rights are approved for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk and RIA/ru.
  Original text stays verbatim and English is stored separately. `TRANSLATION_MODE=off` remains the
  runtime default; enabling translation still requires the pinned provider/model boundary, and
  models never choose or verify quotes.
- Fix RT timeout and Xinhua's stale HTTP-only feed; improve TASS/RIA quote yield.
- Keep GDELT discovery-only and Bloomberg/FT/Economist explicitly partial without full-text routes.
- Approved `live-feed-v3` (32 real articles across ten sources, 47 human-approved labels, seven
  non-relevant controls and six held-out test articles). Topic rule 1.3.1 accepts all 25 relevant
  articles and rejects all seven controls. The approved historical run measured
  `article_recall=0.92`; a fresh offline lane rerun on 2026-11-28 remains red at
  `article_recall=0.60`, quote/span/metadata accuracy `0.4894`, and speaker accuracy `0.7872`, with
  judge calibration disabled. See RV-20 in [09 — Review required](09-review-required.md). The Le
  Monde and Suspilne articles still have no approved quote labels; adding one in either is optional
  coverage expansion. Blob replay does not enable disabled sources or grant collection rights.

### FR-2.3 — live collection and backfill

- Operator sign-off for the completed 57-day both-source backfill is still deferred. The evidence
  remains in `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`: 1,200 quotes, 429 gaps
  and zero fatal discovery issues.
- The estimator now calibrates `expected_cache_hit_rate` from the prior identical run's paid calls.
  Re-run a metered window to confirm the ±20% target with the direct counters.
- `CallMeter` now reports attempted calls, billed calls, cache hits and duplicate billed calls in
  backfill manifests, replacing the earlier indirect duplicate-call evidence.
- Human first-hand sign-off is recorded for all 12 enabled sources. TASS, Xinhua and Global Times
  remain claim-only; AP is not signed off while counsel review is pending.

### FR-2.3b — Dagster-only live control plane

The current checkout still allows live collection from direct CLI commands and in-process
`dagster asset materialize` runs. The intended end state is UI/daemon-managed live acquisition,
while offline fixture/blob runs remain available from the CLI.

- Dagster now exposes `manual_source_fetch_job` and `source_admission_probe_job`. Both default to
  plan-only; `live: true` is required for network work.
- `mq run --live`, `mq fetch --live`, live CLI backfills and live source actions remain available and
  print a non-blocking recommendation to use Dagster. No strict CLI guard was added.
- Daily, manual fetch, probe and archive jobs share the `collection=media_quotes` concurrency tag
  with limit 1; the existing archive-specific tag also remains.
- `mq dagster` now reports code defaults, process flags, `.env` flags and persisted schedule/sensor
  state before daemon startup.
- `BackfillConfig` now preserves `allow_paid` and `max_calls` and passes them into the backfill
  service with a bound call meter.
- The archive loop supports cooperative cancellation via `cancel_check`; browser teardown already
  has a bounded shutdown deadline.
- Manifests and fetch/probe results now carry `orchestrator_run_id` from Dagster while preserving
  the deterministic `run_id` used for resume.
- Shutdown order is documented in [05d — Operations](05d-operations.md#shutdown-order): terminate
  runs, stop schedules/sensor, then stop the daemon terminal. Closing the browser UI is not shutdown.

### FR-2.4 — digest fidelity

- Enable the review SLA sensor deliberately (export the process flag and use `-EnableSensor`, or
  start it in the UI; [how](05d-operations.md#dagster-automation)). The sensor is running and its
  alert path is tested; a live 24-hour breach drill remains an operational rehearsal.
- Expand the three confirmed obsolete labels into a larger held-out set. The RV-10 review is
  complete for all five flags: the operator rejected both same-interview false positives, and the
  three confirmed labels remain unchanged. Canonical-ID reconciliation and more human labels are
  still required before expansion. Current precision is 1.0 but the sample is too small; see
  [09a — Obsolescence review](09a-obsolescence-review.md).
- Keep judge calibration under review: `nvidia/nemotron-3.5-lightning:free` with the task-specific
  relevance rubric currently scores kappa 0.7962 on 32 labelled articles with zero escalations.
  Revalidate on any expanded gold set without lowering the 0.70 threshold.
- Attribution, section and speaker extraction pass the approved v3 gold-set checks: quote/span/
  metadata accuracy 1.0, section accuracy 0.9787 and speaker accuracy 0.9149 (informational).
  Preserve these regressions as tests and recheck on the expanded candidate.

### OUT-3 and Q-4 — dashboard and quality

- Deploy the dashboard with its password secret and HTTPS reverse proxy; confirm Markdown, logs and
  coverage render in the target environment.
- The dashboard mode label now follows the selected audit's `provenance` and `source_mode`, not only
  the Postgres provider configuration.
- `quote_html` is not captured for text-only live extraction; the formatting gap is documented and
  remains open.
- Confirm whether pending obsolescence proposals should persist with `is_obsolete=false` before
  human sign-off.
- Measure cleaning, relevance and metadata accuracy on real mandatory-source articles.
- Run a live load test with no transaction over 60 seconds.
- Cold-partition detachment and tombstone-hash restore tests exist; the workspace `restore-drill`
  needs a genuine second export rather than a different day's export, and a quarterly rehearsal is
  still pending.

### Production operations

- A workspace restore drill passes against an identical exported reference. A full production
  backup/restore rehearsal remains pending; there is no downgrade migration.
- The OTLP collector is defined in `docker-compose.yml` and `OTEL_ENABLED=true`, but a durable
  production exporter still needs deployment before traces count as production evidence.
- Dagster instance storage now uses a separate Postgres `dagster` database via
  `DAGSTER_DATABASE_URL`; the launcher scripts export `.env` values and the daemon is live.
- Collection jobs share the `collection=media_quotes` concurrency limit of 1; multi-host operation
  still requires distributed locking or Postgres-backed manifests.
- Browser setup is standardised on the locked `render` dependency group:
  `uv sync --frozen --all-extras --group render`.
- A `scheduled_blob_prune` Dagster asset and job are registered. It is plan-only unless
  `execute: true`, and the standalone `scripts/ops/blob_prune_scheduled.ps1` helper remains available.

## Completed

- Verbatim quote whitespace in the digest renderer, with Markdown heading/link neutralisation.
- Licence word cap applied to translated text as well as the original.
- Exact-span target of 100% documented against a 0.95 automated acceptance floor.
- DNS validation pinned to the connected IP (including shared clients), removing the advisory gap.
- Bounded historical archive discovery with resumable manifests, a 365-day cap and a source filter.
- Automated admission probing for robots/terms and route reachability; probes grant no rights.
- Same-speaker obsolescence proposals with queue merging and atomic persistence.
- Read-only quote/article browsing in the dashboard, plus a configured Git remote.
- PDF extraction and a 10 MB fetch cap, with fail-closed metadata checks.
- Consolidated `migrations/schema.sql`; live rows preserved and `audit_events` partitioned.
- Scoped artifacts, canonical-path rules and provenance tags on stored records.
- Reuters dated-sitemap walk and opt-in headful Playwright browser route, with per-day gaps.
- Fail-closed mandatory-source coverage, backfill scope checks and PDF metadata checks.
- Pinned model snapshots, decision caching, redacted logs and gold-set evaluation.
- Clause-bounded speaker attribution, speaker-preserving database exports and immutable article blob
  references on re-ingest.
- Browser URL validation, byte caps, pacing and bounded caller timeouts; concurrent backfill issue
  merging; distinct same-day Tier-1 run IDs; canonical unfiltered archive scope; graph-purge partial
  failure reporting.
- Fixture evaluation anchored to labelled gold-set dates; both synthetic sets run in the quality gate.
- Bidirectional environment checks, generated-requirements freshness, safe brute-discovery defaults
  and removal of the deprecated no-op `--offline` CLI flag.
- Canonical nested `audit` and `maintenance` commands, exact per-command flags and hidden legacy
  aliases; ignored shared flags removed.
- Focused scraper subcommands, plan-only destructive wrappers, a thin turnkey wrapper and one-off
  repairs moved under `scripts/migrations/`.
- Documentation QA covers script inventories and flag drift; Makefile and PowerShell gate parity is
  tested.
- Dashboard per-session lockout and observed-month retention plans.
- 57-day local BBC + Reuters backfill (2026-10-01 through 2026-11-26): 1,200 quotes, 429 gaps and
  zero fatal discovery issues; point-in-time workspace evidence, not production completeness.
- 2026-11-24 Tier-1 canary: two BBC `live_feed` quotes from official-feed discovery, with Reuters
  HTTP 401 disclosed as a gap. Point-in-time evidence only, not proof of completeness.
