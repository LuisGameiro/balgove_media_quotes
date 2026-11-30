# 06 — What is left

Open work first, grouped by the requirement it limits. The completed section records milestones, not
a checklist to maintain.

## Open work

Operator decisions are tracked separately in [09 — Review required](09-review-required.md); technical
work below should not silently resolve them.

### FR-2.2 — daily source checks

- Start `daily_digest_schedule` deliberately with `enable_automation.ps1 -EnableSchedules` after
  setting the effective `.env` flag. Start `tier1_six_hourly_schedule` separately in **Automation** or
  with the Dagster CLI; the script does not start tier schedules. Check persisted state first. See
  [Dagster automation](05d-operations.md#dagster-automation).
- RV-21 is confirmed: the authorized manual Tier-1 partition `2026-11-28` returned `partial`, disclosed
  Reuters `no_daily_feed` and BBC `official_feed` gaps, produced a digest and passed all six asset
  checks. The single control plane is live with schedules/sensor running. Continue recording failures
  as coverage gaps; archive/backfill runs remain fail-closed.
- Reuters archive backfill walks the dated HTML sitemap pages only (2026-11-26), with a compiled
  keyword prefilter, one retry after a blocked page and a 100-article daily cap. The opt-in headful
  Playwright browser route collected real Reuters quotes in a live run, but DataDome still blocks
  some article pages intermittently and the strict topic gate rejects many fetched articles. Supply
  a licensed Reuters endpoint or authorised samples for fully reliable coverage.
- AP, Guardian Open Platform and NYT APIs were blocked as unlicensed on 2026-11-29; leave them disabled with no licence reference until counsel/route evidence changes. Guardian RSS and NYT public RSS remain metadata-only and are not quote sources.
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
- RT timeout, Xinhua's stale HTTP-only feed and low TASS/RIA quote yield are accepted as blocked/deferred;
  revisit only when access or route evidence changes.
- Keep GDELT discovery-only and Bloomberg/FT/Economist explicitly partial without full-text routes.
- Approved `live-feed-v3` (32 real articles across ten sources, 47 human-approved labels, seven
  non-relevant controls and six held-out test articles). Topic rule 1.3.1 accepts all 25 relevant
  articles and rejects all seven controls. RV-20's extraction regression is fixed: the offline
  rerun measures `article_recall=0.92`, quote/span/metadata/category accuracy `1.0`, section
  accuracy `0.9787`, and speaker accuracy `0.7872` (informational). The paid-judge run recorded
  kappa `0.7108`, zero escalations and obsolete precision `1.0`; offline runs disable the judge.
  The Le Monde and Suspilne articles still have no approved quote labels; adding one in either is
  optional coverage expansion. Blob replay does not enable disabled sources or grant collection
  rights.

### FR-2.3 — live collection and backfill

- Operator sign-off was recorded on 2026-11-29: the completed 57-day both-source backfill is
  accepted as coverage and provenance evidence with its 429 gaps disclosed. The evidence remains
  in `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`: 1,200 quotes and zero fatal
  discovery issues. This is not proof of production completeness; estimator accuracy and Q-4
  remain open.
- The estimator now calibrates `expected_cache_hit_rate` from the prior identical run's paid calls.
  Operator decided 2026-11-29 to use the existing 2026-11-27 metered evidence; the ±20% target remains open.
- `CallMeter` now reports attempted calls, billed calls, cache hits and duplicate billed calls in
  backfill manifests, replacing the earlier indirect duplicate-call evidence.
- Human first-hand sign-off is recorded for all 12 enabled sources. TASS, Xinhua and Global Times
  remain claim-only; AP is blocked as unlicensed and is not signed off.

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
  start it in the UI; [how](05d-operations.md#dagster-automation)). The sensor is running; the
  24-hour breach path passed its drill on 2026-11-29 via the two orchestration sensor tests.
- Expand the three confirmed obsolete labels into a larger held-out set. The RV-10 review is
  complete for all five flags: the operator rejected both same-interview false positives, and the
  three confirmed labels remain unchanged. Canonical-ID reconciliation and more human labels are
  still required before expansion. Current precision is 1.0 but the sample is too small; see
  [09a — Obsolescence review](09a-obsolescence-review.md).
- Keep judge calibration under review: `nvidia/nemotron-3.5-lightning:free` with the task-specific
  relevance rubric currently scores kappa 0.7108 on 32 labelled articles with zero escalations.
  The completion-token default is 4000 so reasoning output can finish. Revalidate on any expanded
  gold set without lowering the 0.70 threshold.
- RV-20 is closed: surface names such as `Peskov` are preserved and resolved alongside normalized
  full names such as `Dmitry Peskov`; bare cues and byline-as-speaker remain invalid. Full v3
  evaluation passes. Speaker accuracy is 0.7872 (informational), versus 0.9149 in the approved
  historical run.

### OUT-3 and Q-4 — dashboard and quality

- Local dashboard HTTPS is active at `https://dashboard.localhost:8443` (fallback
  `https://localhost:8443`) behind Caddy's internal CA, bound only to `127.0.0.1`. No public
  reachability is required by the operator; the internal root is not publicly trusted.
- The dashboard mode label now follows the selected audit's `provenance` and `source_mode`, not only
  the Postgres provider configuration.
- `quote_html` is not captured for text-only live extraction. Operator accepted the documented gap
  on 2026-11-29; no code capture is planned for this extraction path.
- Pending obsolescence proposals are kept with `is_obsolete=false` and excluded from publication
  until a human verdict (decision recorded 2026-11-29).
- Existing `live-feed-v3` accuracy evidence and the 60-second staging load test are recorded. The
  real-source sample, reviewers (Manuel and Luis), adjudicator (Gameiro) and sealed final split are
  approved; the human labels are still pending (RV-15/Q-4).
- Cold-partition detachment and tombstone-hash restore tests exist. The database-backed
  `restore-drill --from-db` path and quarterly runner are implemented; production service-account
  registration is documented in [05d — Operations](05d-operations.md#production-registration-runbook)
  and is intentionally not registered on this local host.

### Production operations

- `scripts/ops/backup_restore_rehearsal.ps1` performs a real scratch `pg_dump`/`pg_restore` with
  empty-DB and production-URL guards, then bootstraps, doctors, verifies restored records with
  `restore-drill --from-db`, and re-verifies isolated scratch artifacts. Operator evidence records a
  successful 2026-11-28 Postgres 16 rehearsal. `quarterly_restore_rehearsal.py` implements the
  approved quarterly cadence. The local task was removed; the production service-account procedure
  is documented for the production host owner (RV-16).
- `docker-compose.yml` runs one `dagster-daemon` (no webserver or run worker) with Postgres-backed
  `DAGSTER_DATABASE_URL` and shared `var/dagster` and `var/output` mounts. Run one daemon per
  instance database; do not run a host `dagster dev` against the same database.
- `PERSIST_TO_POSTGRES=true` enables Postgres advisory locks that serialize artifact writes;
  offline runs are a no-op. Multi-host deployments also need a shared blob volume, while local
  manifests stay single-writer. The legacy `MULTI_HOST` setting is unused. Production multi-host
  enablement remains gated (RV-18).
- Browser setup uses Playwright's bundled Chromium: `uv sync --frozen --all-extras --group render`
  then `uv run playwright install chromium` (no system Chrome channel). The bounded 2026-11-28
  Reuters sample used that route: 6 URLs discovered, 0 fetched, 0 quotes; article pages returned 401
  and two sitemap parts returned 404. No recurring Reuters schedule was created.
- `daily_blob_prune_plan_schedule` (04:30 UTC) is RUNNING with an empty reviewed
  `<OUTPUT_DIR>/tombstones.json`; it reports plan-only results. `weekly_blob_prune_execute_schedule`
  (Monday 05:00 UTC) remains STOPPED and is not started by `enable_automation.ps1`. Execution refuses
  an empty manifest, a missing Postgres reference verification, or a nonzero maintenance exit.
  Starting the delete schedule awaits a real reviewed manifest (RV-19).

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
- RV-20 extraction regression closed after preserving surface-name aliases and raising the
  reasoning-model completion budget to 4000 tokens; paid-judge evidence remains separate from
  the offline gate.
- RV-21 confirmed by the authorized manual Tier-1 partition: zero relevant quotes degraded to
  `partial` with disclosed gaps and a digest, and every asset check passed. Archive/backfill remains
  fail-closed.
- Full repository gate passes: 2,001 tests, 90.58% coverage, build, smoke, requirements, static
  checks and both synthetic evaluations.
- One-day Reuters brute-force sample executed: 6 URLs discovered, 0 fetched, 0 quotes; article
  pages returned HTTP 401 and two sitemap parts returned 404.
- Real Postgres 16 scratch restore rehearsal passed: bootstrap, doctor, database-backed
  restore-drill and reverify; 7 records repaired and 1 expected quarantine. The schema now permits
  `quarantined`; production scheduling is documented and no local task remains registered.
- Local dashboard HTTPS is active at `https://dashboard.localhost:8443`; the root and health endpoint
  return 200 through Caddy internal TLS.
- 60-second staging load test passed with 10 readers: zero errors, HTTPS p95 125 ms, Postgres
  read p95 406 ms, and no increase in idle transactions.
