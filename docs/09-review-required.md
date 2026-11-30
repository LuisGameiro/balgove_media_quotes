# 09 — Review required

This is the operator review register. It lists decisions that cannot be made safely from code alone:
rights, human labels, deployment secrets, production rehearsals and policy choices. Items marked
**Deferred** are deliberately unchanged. Items marked **Open** need a decision before the next
implementation step. A state such as **tooling implemented — action pending** means the code or
config exists but the real-world rehearsal, deployment or enablement has not happened; it is not a
closure.

## Decisions already recorded

- `live-feed-v3` remains approved: 32 real articles, 47 human-approved quote labels, seven
  non-relevant controls, three negatives and three obsolete IDs. The Anadolu article and its two
  approved labels remain in the gold set; its config is archived for evaluation only. RV-20's
  extraction regression is closed: the offline rerun measures `article_recall=0.92`,
  quote/span/metadata/category accuracy `1.0`, section accuracy `0.9787`, and speaker accuracy
  `0.7872`. The paid-judge run recorded kappa `0.7108`, zero escalations and obsolete precision
  `1.0`; offline runs disable the judge.
- Human first-hand sign-off is recorded for the 12 enabled sources. TASS, Xinhua and Global Times
  remain `claim_only=true`.
- The active registry now has 26 sources. Anadolu is retired from collection and archived under
  `data/retired_sources/`; Yonhap is deleted. AP remains Tier 5 and is blocked as unlicensed.
- Translation rights were approved on 2026-11-28 for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk
  and RIA/ru. Original text stays verbatim and English is stored separately. `TRANSLATION_MODE=off`
  remains a separate runtime choice.
- The real-source Q4 setup is approved: 24 BBC/Reuters articles from 2026-10-01…2026-11-26, Manuel
  and Luis as independent reviewers, Gameiro as adjudicator, and a sealed final split. Human labels
  are still pending; see [the labeling packet](evidence/real-source-labeling-packet-2026-11-29.md).
- The digest inference evidence will use the `openrouter/free` alias by user decision and generate
  one digest per selected day. Formatting and fetch limits are accepted: verbatim text, not HTML
  fragments, and a 10 MB fetch cap.
- Tier 2 and Tier 3 Dagster schedules are confirmed to remain running. RV-21 is confirmed by the
  authorized manual Tier-1 partition on 2026-11-28: the run was `partial`, disclosed Reuters
  `no_daily_feed` and BBC `official_feed` gaps, produced a digest and passed all six asset checks.
  Archive/backfill runs remain fail-closed.
- The quarterly restore cadence is approved. The local workstation task was removed; production
  service-account registration is documented in
  [05d — Operations](05d-operations.md#production-registration-runbook) for the production host owner.
- The operator chose local-only dashboard access. `dashboard.localhost:8443` is served through
  Caddy's internal CA and bound to `127.0.0.1`; no public domain or public reachability is required.
- Live CLI commands remain available and print a non-blocking recommendation to use Dagster.
- Dagster instance storage uses a separate Postgres `dagster` database. The launcher scripts export
  `.env` values. The shared collection concurrency limit is 1.
- Re-running the backfill does not delete existing articles: completed days are skipped and
  `--retry-empty` re-enters days recorded as empty; `--retry-partial` re-enters days with disclosed gaps.
- Backfill sign-off (2026-11-29, Luis Ganeiro): accept the 57-day BBC/Reuters run as coverage and
  provenance evidence with 429 disclosed gaps. Evidence:
  `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`. This does not close estimator accuracy,
  Q-4, or production-completeness work.
- RV-10 review is complete for all five live flags: the three confirmed labels remain confirmed,
  and the operator rejected `Q-20261126-0343` and `Q-20261126-6050` as non-superseding same-interview
  pairs. Gold-set IDs and thresholds are unchanged.
- The 2026-11-27..28 canary produced 20 quotes: Kyiv Independent 8, The Hindu 6, The Indian Express 6,
  Anadolu 0 and Yonhap 0. This is retained as historical evidence, not active source state.

## Decision register

| ID | Decision | State | Recommendation | Evidence |
| --- | --- | --- | --- | --- |
| RV-01 | Sign off the completed 57-day backfill: 1,200 quotes, 429 gaps, zero fatal discovery issues | Approved — accepted with disclosed gaps | Coverage/provenance evidence accepted on 2026-11-29; not production-completeness proof. Estimator accuracy and Q-4 remain open | [Tracked operator evidence](evidence/operator-decisions-2026-11-29.md#57-day-backfill) |
| RV-02 | Decide strictness for guarding `mq run --live`, `mq fetch --live`, live CLI backfills and live source actions | Approved | Keep CLI paths available and print soft Dagster guidance | `src/media_quotes/cli/app.py`, [06 — What is left](06-whats-left.md#fr-23b--dagster-only-live-control-plane) |
| RV-03 | Confirm whether Tier 2 and Tier 3 Dagster schedules should remain running | Confirmed | Keep both schedules running | `src/media_quotes/orchestration.py`, Dagster **Automation** |
| RV-04 | AP counsel review and HTTP 401 remediation | Confirmed blocked 2026-11-29 | Tier 5, disabled, `rights_status=blocked`, empty licence reference; revisit only with counsel approval and a working full-text route | `data/sources/ap.json`, [03 — Sources](03-sources.md) |
| RV-05 | Provide a Guardian API key and licensed NYT full-text route | Confirmed blocked 2026-11-29 | Guardian Open Platform and NYT APIs disabled with blocked rights and no licence reference; Guardian RSS and NYT public RSS remain metadata-only | [03 — Sources](03-sources.md) |
| RV-06 | Supply a licensed Reuters daily endpoint or authorised samples | Licence confirmed sufficient; route blocked | Operator confirmed the Reuters licence is sufficient on 2026-11-29. Daily feed remains unavailable (HTTP 401/404); no recurring schedule | `var/output/audit/production-readiness-2026-11-28.json`, `src/media_quotes/ingestion/brute.py` |
| RV-07 | Decide whether to re-canary or delete Anadolu | Approved — retired | Remove from active collection and routes; archive the config only for approved v3 evaluation | `data/retired_sources/anadolu.json`, `data/gold_set/live-feed-v3-review.md` |
| RV-08 | Decide whether to fix or delete Yonhap | Approved — deleted | Remove the source config, routes and synthetic fixtures | Canary manifest in `var/output/audit/backfills/` |
| RV-09 | Translation-rights sign-off for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk and RIA/ru | Approved | Preserve original text and store English separately; runtime translation still requires `TRANSLATION_MODE=translate` | Four route configs in `data/sources/`, [03 — Sources](03-sources.md#other-sources-and-languages) |
| RV-10 | Expand the three confirmed obsolete labels into a larger held-out set | Reviewed — expansion open | Both same-interview false positives were rejected by the operator; reconcile canonical IDs and obtain more human labels before expanding | [09a — Obsolescence review](09a-obsolescence-review.md) |
| RV-11 | Add an approved quote to Le Monde or Suspilne | Optional | Only if broader gold-set coverage is wanted; governance already passes | `data/gold_set/live-feed-v3-review.md` |
| RV-12 | Decide whether pending obsolescence proposals persist with `is_obsolete=false` before sign-off | Decided 2026-11-29 | Keep proposals stored but excluded from publication until a human verdict | [05c — Governance](05c-governance.md#review) |
| RV-13 | Deploy the dashboard with password secret and HTTPS reverse proxy | Closed — local HTTPS active | `dashboard.localhost:8443` and the localhost fallback return 200 through Caddy internal TLS; loopback-only, no public reachability required | `docker/caddy/Caddyfile`, `var/output/audit/production-readiness-2026-11-28.json`, [05d — Operations](05d-operations.md#dashboard) |
| RV-14 | Accept or close the `quote_html` formatting gap for text-only live extraction | Accepted — documented gap | No code capture for text-only extraction; keep the gap documented | [06 — What is left](06-whats-left.md#out-3-and-q-4--dashboard-and-quality) |
| RV-15 | Prove real-source cleaning, relevance and metadata accuracy, plus a live load test with no transaction over 60 seconds | Staging load test passed; real-source labels pending | 10 readers for 60 seconds per phase: HTTPS p95 125 ms, Postgres reads p95 406 ms, zero errors, no increase in idle transactions. Human-label setup is approved; see [labeling packet](evidence/real-source-labeling-packet-2026-11-29.md) and [evaluation template](evidence/real-source-evaluation-2026-11-29.md) | [Tracked operator evidence](evidence/operator-decisions-2026-11-29.md#staging-checks), [08 — Capabilities and operations](08-capabilities-and-operations.md) |
| RV-16 | Perform full backup/restore and quarterly restore-drill rehearsals | Local rehearsal passed; production scheduling documented | Postgres 16 dump/restore, bootstrap, doctor, database-backed restore-drill and reverify passed; 7 repaired and 1 expected quarantine. No local task remains registered; production service-account registration belongs to the production host owner | [Tracked operator evidence](evidence/operator-decisions-2026-11-29.md#restore-rehearsal), `scripts/ops/quarterly_restore_rehearsal.py`, [05d — Production registration](05d-operations.md#production-registration-runbook) |
| RV-18 | Approve multi-host Dagster operation design | Approved / implemented — production use gated | `PERSIST_TO_POSTGRES=true` enables advisory locks; multi-host use also needs a shared blob volume and reviewed deployment. Legacy `MULTI_HOST` is unused | `src/media_quotes/db/locking.py`, `var/dagster/dagster.yaml`, [06 — What is left](06-whats-left.md#production-operations) |
| RV-19 | Authorise `scheduled_blob_prune` with `execute: true` and a tombstone manifest | Plan schedule RUNNING; execute STOPPED | Empty reviewed manifest at `<OUTPUT_DIR>/tombstones.json`; plan runs at 04:30 UTC, weekly execute stays stopped until a real manifest is approved | `daily_blob_prune_plan_schedule`, `weekly_blob_prune_execute_schedule`, [05c — Governance](05c-governance.md#blob-prune) |
| RV-20 | Resolve the offline v3 attribution regression | Closed — fixed | Preserve surface names (`Peskov`) alongside normalized speakers (`Dmitry Peskov`); bare cues and byline-as-speaker remain invalid. Full evaluation passes | `var/output/audit/eval-live-feed-v3.json`, `src/media_quotes/processing/verification.py`, `tests/unit/verification/test_verification_stages.py` |
| RV-21 | Restore successful scheduled Tier-1 live collection | Closed — manual run confirmed | Authorized partition `2026-11-28` returned `partial` with two disclosed gaps, a digest and all six asset checks passing; archive/backfill remains fail-closed | `var/output/audit/runs/live-t1-r-bbe81173/audit-2026-11-28.json`, Dagster run `5a3ee53e-f563-4ecb-9592-d3a1ec83406a` |

## Human evidence review checklist

- **RV-10:** freeze approved IDs, reconcile candidates to canonical IDs, use independent labels and
  adjudication, then version the expanded held-out set. Keep all thresholds unchanged.
- **RV-15 / Q-4:** freeze the real-source sample by source and date, keep calibration and final samples
  separate, double-label article relevance, quote/span, metadata, section and speaker, adjudicate
  disagreements, and report per-source plus overall metrics with unresolved gaps.

Reviewers own the labels and verdicts. Code and models may prepare packets and calculate metrics, but
they must not invent human evidence.

## Integrated review — 2026-11-28

Scope: the integrated `main` history through `000f885`, plus the principal-review fixes in the current working tree.

| Check | Result |
| --- | --- |
| Env sync, data validation and docs QA | Pass |
| Ruff format and lint | Pass |
| mypy strict and basedpyright | Pass |
| Synthetic v1/v2 evaluation | Pass; v2 topic recall `0.859`, precision `1.0` |
| Full `live-feed-v3` evaluation | Paid-judge run passes; offline extraction checks pass, judge/obsolete checks require the paid-judge environment |
| Manual Tier-1 partition `2026-11-28` | Pass — `partial`, two disclosed gaps, digest produced, all six asset checks passed |
| 18:00 UTC scheduled Tier-1 run | Fail — stale Dagster code server; historical evidence |
| Dagster control-plane reload | Pass — one daemon, webserver on 3000, schedules/sensor RUNNING |
| Build, CLI smoke and requirements freshness | Pass |
| Local Postgres/Neo4j integration | Pass |
| Docker image build/runtime smoke | Build passes as `media-quotes:principal-fixes`; local runtime smoke blocked by an environmental `input/output error` that also affects unmodified `python:3.12-slim` |
| Full pytest with coverage | 2,001 passed; coverage 90.58% |
| Reuters one-day brute-force sample | Executed — 6 discovered, 0 fetched, 0 quotes; HTTP 401/404 blocked |
| Scratch restore rehearsal | Pass — bootstrap, doctor, database-backed restore-drill and reverify; 1 expected quarantine |
| Quarterly restore runner/runbook | Pass — real run cleaned up scratch DB/artifacts; production service-account registration documented; no local task registered |
| Local dashboard HTTPS | Pass — `dashboard.localhost:8443`, Caddy internal TLS, root/health 200, loopback-only |
| 60-second staging load test | Pass — 10 readers, zero errors, p95 125 ms HTTPS / 406 ms Postgres |

### Resolved findings

1. **Neo4j 6 compatibility** — `consume_write()` now prefers `gql_status_objects` and falls back to
   `notifications` only for older drivers.
2. **Offline gate isolation** — Makefile and PowerShell eval steps disable the judge and translation,
   and the PowerShell step now removes truly unset variables instead of restoring empty strings.
3. **Dashboard test isolation** — tests patch `get_settings` to the explicit settings object while
   keeping the production settings-mismatch guard.
4. **Local env drift** — the missing completion-token setting was added locally and the default was
   raised to `4000` so reasoning models can emit final JSON.
5. **Name aliases** — extraction preserves the surface name and verification accepts it alongside
   the normalized full speaker; bare cues and byline-as-speaker still fail.
6. **Daily zero-quote policy** — checked mandatory sources with no relevant quotes now degrade with
   gaps; missing coverage or all-mandatory collector failures still fail. Archive/backfill remains
   fail-closed. The authorized manual Tier-1 partition and all six asset checks passed.
7. **Quarantine schema** — `quotes.verification_status` now accepts `quarantined`, with an
   idempotent constraint upgrade for existing databases.
8. **Restore runbook** — `restore-drill --from-db` verifies IDs/content hashes from the restored
   Postgres database before reverification. Expected quarantine no longer fails the rehearsal.
9. **Scoped audit selection** — the newest scoped audit beats a stale canonical audit for the same
   partition, so checks read the run that just materialized.
10. **Quarterly restore** — the runner creates a unique scratch database, uses matching Postgres 16
    clients, drops only that database and removes successful-run production-copy artifacts.

### Documentation corrections retained

- `synthetic-v2` topic recall is `0.859`, not `1.0`; topic precision is `1.0`.
- The approved historical v3 speaker accuracy was `0.9149`; the current offline extraction run
  measures `0.7872`. Speaker accuracy remains informational, not an acceptance threshold.
- Scheduled-run times are recorded in Dagster **Automation**, not as a permanent “next run” promise.

## Review commands

Run these before deciding:

```bash
mq eval --gold-set live-feed-v3 --full
mq dagster
mq doctor
mq maintenance review --action list --provenance live_feed
python scripts/ci/validate_data.py
python scripts/ci/docs_qa.py
```

For rights and source-state review:

```bash
mq sources --action list
```

Probes do not grant rights and must not be treated as approval. Anadolu and Yonhap are no longer
active sources and must not be probed through the active registry.

## Decision template

For each ID, record:

- Decision: approve / reject / defer
- Scope: source, route, label set or deployment
- Evidence reviewed: path or run ID
- Conditions: what must be true before implementation
- Owner: operator name
- Date: ISO date

Do not record a decision here without the evidence path. Do not treat a technical probe, a green
test, or a passing gold set as rights approval.
