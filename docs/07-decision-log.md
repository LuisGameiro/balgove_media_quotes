# 07 — Decision log

Material design decisions, including ones made before this document set existed. Status describes
the current checkout. [`Test_News.md`](Test_News.md) remains the assignment.

A row reads **Active** unless the status says otherwise — the exceptions (stopped schedules,
pending evidence, partial rollout) are the ones worth reading. Paths in **Where** are relative to
`src/media_quotes/` unless they start with `scripts/`, `data/` or `docs/`.

| ID     | Decision                                                               | Why                                                 | Where                                             | Status                                               |
| ------ | ---------------------------------------------------------------------- | --------------------------------------------------- | ------------------------------------------------- | ---------------------------------------------------- |
| DEC-01 | Reuters and BBC stay mandatory behind T0                               | Preserve the brief without unapproved retrieval     | `registry.py`, `src/media_quotes/ingestion/fetch.py`, schema                 | Active; Reuters 401, dated-sitemap and opt-in browser route |
| DEC-02 | Digest is internal-only                                                | Verbatim republication needs rights review          | `config.py`, dashboard auth                       | Active; territory is metadata only                   |
| DEC-03 | Versioned gold set with recall, precision and κ targets                | Make "material" measurable                          | `src/media_quotes/governance/gold_set.py`, `src/media_quotes/governance/evaluation.py`                    | Active; production evidence pending                  |
| DEC-04 | Dagster for daily partitions and checks                                | Repeatable, auditable runs                          | `orchestration.py`                                | Active; code defaults stopped, local/persisted state can run |
| DEC-05 | Pin model snapshots and cache by content/version                       | Temperature zero is not determinism                 | `src/media_quotes/ai/llm_live.py`, `src/media_quotes/ai/llm_openrouter.py`                | Active; live use needs Postgres                      |
| DEC-06 | Keep evaluation in-house with strict Pydantic contracts                | Avoid an external eval service                      | `src/media_quotes/governance/evaluation.py`, `cli/eval.py`                    | Active                                               |
| DEC-07 | JSON logs, redaction and optional OTLP                                 | Trace articles without leaking secrets              | `observability.py`                                | Active; collector deployment pending                 |
| DEC-08 | Static extraction first, rendered JS optional                          | Handle JS pages without weighing every run          | `src/media_quotes/processing/extraction.py`, PDF extractor                    | Active; route validation pending                     |
| DEC-09 | Neo4j is an optional derived projection                                | Postgres stays authoritative                        | `graph/`                                          | Active, opt-in                                       |
| DEC-10 | Cap quotes at 60 words, require attribution, territory is metadata     | Conservative licence policy; owner approved increase from 30 to 60 on 2026-11-27 | `src/media_quotes/governance/rights_guard.py`, `config.py`                    | Active; word cap also applied to translated text     |
| DEC-11 | Balgove Innovations owns rights sign-off                               | Clear accountability                                | Registry notes and operator process               | Active                                               |
| DEC-12 | Calibrate judge agreement on human labels                              | LLM judgement is not ground truth                   | `src/media_quotes/ai/judge.py`, `src/media_quotes/governance/gold_set.py`                         | Active; evidence pending                             |
| DEC-13 | State-controlled material is claim-only                                 | Prevent perspective becoming fact                   | Registry policy and schema                        | Active; six sources claim-only                       |
| DEC-14 | Licence risk needs recorded approval                                   | Automated access stays fail-closed                  | `license_reference`, T0 gate                      | All 26 active sources recorded; grants unverified      |
| DEC-15 | One consolidated idempotent SQL schema instead of Alembic              | Reviewable SQL, no chain to drift                   | `bootstrap.py`, `migrations/schema.sql`           | Active; backup/restore is rollback                   |
| DEC-16 | uv, ruff, strict mypy and 85% branch coverage                          | Consistent engineering baseline                     | `Makefile`, `scripts/ci/check.ps1`, CI            | Active                                               |
| DEC-17 | Obsolescence needs evidence, review and a 24-hour SLA                  | Avoid hiding quotes on weak judgement               | `risk_controls/obsolescence.py`, `pipeline.py`    | Daily proposals wired; evidence pending              |
| DEC-18 | Estimate backfill cost and prefer cached decisions                     | Avoid surprise spend                                | `risk_controls/budget.py`, `cli/ops.py`           | Estimate only; it cannot cap provider spend          |
| DEC-19 | Partition audit events and bound retention                             | Control growth without losing evidence              | `migrations/schema.sql`, `retention.py`           | Partitioning live; drill pending                     |
| DEC-20 | Source JSON configs are authoritative; CSV is a mirror                 | One structured source of truth                      | `source_configs.py`                               | Active                                               |
| DEC-21 | Default to offline fixtures and local JSONL                            | Safe deterministic development                      | `pipeline.py`, `src/media_quotes/processing/export.py`                        | Active                                               |
| DEC-22 | Versioned topic rules and deterministic dedupe                         | Explainable selection                               | `src/media_quotes/governance/relevance.py`, `src/media_quotes/processing/curation.py`                     | Active; rule 1.3.1 passes all v3 topic labels                |
| DEC-23 | Dashboard is read-only and password-gated                              | Reduce exposure of internal quotes                  | `dashboard.py`                                    | Active                                               |
| DEC-24 | Probe registered URLs; approval is not health                          | Avoid false failures from homepages                 | `scripts/diagnostics/test_scraper.py`             | Active; 11 live-verified on 2026-11-24               |
| DEC-25 | Enable validated tiers for validation, claim-only where required        | Owner asked for all-source validation               | Source configs, validation rules                  | Superseded; 12 Tier 1–3 enabled; Anadolu archived, Yonhap deleted, AP Tier 5; 3 Tier 4 disabled |
| DEC-26 | Proof runner uses fixtures or supplied samples when a live route fails | Maximise proof coverage without keys                | `scripts/diagnostics/source_proof.py`             | Active; proof reports label evidence                 |
| DEC-27 | Pipelines stamp provenance and never use fixtures as live fallback     | Fixtures must not be mistaken for live evidence     | `enums.py`, schema, `src/media_quotes/processing/export.py`                   | Active                                               |
| DEC-28 | Registered official archives are the history source                    | Reconstruct from enumerable feeds, not guessed URLs | `src/media_quotes/ingestion/archive.py`, `src/media_quotes/ingestion/backfill.py`                       | Implemented; 57-day local backfill completed 2026-11-27 |
| DEC-29 | Admission probes grant no rights and enable nothing                    | Automated checks cannot bypass T0                   | `src/media_quotes/ingestion/admission.py`, `cli/ops.py`                      | Active                                               |
| DEC-30 | Canonical artifacts belong to complete live runs                       | Partial runs must not masquerade as canonical       | `cli/common.py`, `src/media_quotes/processing/export.py`, repository          | Active; scoped runs use `runs/<scope>/`              |
| DEC-31 | Fail closed on missing sign-off and zero mandatory quotes              | Gaps are not evidence                               | `source_configs.py`, `pipeline.py`, `cli/eval.py` | Active                                               |
| DEC-32 | Retention is observe-only without live Postgres months                 | Never fabricate a detach plan                       | `cli/maintenance.py`, `retention.py`              | Active                                               |
| DEC-33 | Filter legacy unlabelled artifacts at read time                        | Tagged trees are authoritative                      | `dashboard.py`                                    | Active                                               |
| DEC-34 | Pin the DNS-validated IP to the connection used by the fetch path       | An advisory check cannot stop DNS rebinding         | `src/media_quotes/ingestion/fetch.py`, `src/media_quotes/ingestion/live.py`, `src/media_quotes/ingestion/archive.py`                | Active; Host and SNI preserved                        |
| DEC-35 | Gate Dagster automation behind environment flags                        | Keep live schedules opt-in in every deployment      | `config.py`, `orchestration.py`                    | Active; defaults false, local env/persisted state can override |
| DEC-36 | Use an opt-in headful Playwright browser for the Reuters route           | Let the site's own JavaScript clear its challenge without injecting scripts or bypassing T0 | `src/media_quotes/ingestion/browser.py`, `src/media_quotes/ingestion/backfill.py` | Active; opt-in, 401 gap remains until a run proves it |
| DEC-37 | Run archive backfills as operator-launched Dagster batches of 5 days      | Bound articles read at once and make a long range resumable and auditable | `orchestration.py`, `var/dagster/dagster.yaml` | Active; no schedule; 57-day local run completed; CLI materialize remains in-process |
| DEC-38 | Prefer Dagster for live collection without blocking CLI paths             | One owner for run status, concurrency, cancellation and audit | `orchestration.py`, `cli/app.py`, `docs/06-whats-left.md` | Active as soft guidance; strict CLI guard not approved |
| DEC-39 | Replay cached blobs with evaluation-only source metadata                 | Measure disabled or retired labels without granting collection rights | `cli/eval.py`, `data/retired_sources/` | Active; production registry and T0 gates unchanged |
| DEC-40 | Retire Anadolu and delete Yonhap from active collection                  | Operator decision after zero-quote canaries            | `data/sources/`, `data/retired_sources/` | Active; approved Anadolu labels remain evaluable |
| DEC-41 | Approve translation for four non-English routes                         | Preserve original text and store English separately   | `data/sources/lemonde.json`, `ukrainskapravda.json`, `suspilne.json`, `ria.json` | Active; `TRANSLATION_MODE=off` unchanged |
| DEC-42 | Require a separate dashboard token secret for remember-me cookies    | A leaked password must not forge a session             | `dashboard.py`, `config.py` | Active; 7-day stateless cookies, password change invalidates, old cookies rejected |
| DEC-43 | Re-verify exports against stored evidence, never refetch            | Repair stale text without inventing quotes             | `src/media_quotes/processing/reverify.py`, `cli/maintenance.py` | Active; dry-run by default, recovers speakers from stored text, then preserves IDs/hashes, quarantines failures and regenerates artifacts |
| DEC-44 | Rehearse backup/restore with a real scratch pg_dump/pg_restore       | An export comparison is not a restore test             | `scripts/ops/backup_restore_rehearsal.ps1` | Active; 2026-11-28 Postgres 16 database-backed rehearsal passed; 7 repaired and 1 expected quarantine |
| DEC-45 | Forward collector traces to a managed OTLP endpoint                 | Local debug output is not production telemetry         | `otelcol-config.yaml`, `.env.otel.example` | Deferred by operator 2026-11-28; no endpoint/token required unless the deferral is reversed |
| DEC-46 | Run one Compose `dagster-daemon` with Postgres-backed instance storage | Avoid two schedulers on one instance database        | `docker-compose.yml`, `Dockerfile` | Implemented; no webserver/worker service; do not pair with host `dagster dev` on the same database |
| DEC-47 | Serialize multi-host artifact writes with a Postgres advisory lock   | Local manifests cannot coordinate hosts; no-op offline | `src/media_quotes/db/locking.py`, `config.py` | Implemented; needs MULTI_HOST + PERSIST_TO_POSTGRES + shared blob volume; production enablement gated |
| DEC-48 | Add blob-prune schedules that stay stopped until a manifest is reviewed | Deletion must never be a surprise default           | `orchestration.py` | Schedules exist (daily plan 04:30 UTC, weekly execute Monday 05:00 UTC); STOPPED, not started by enable_automation.ps1, manifest approval pending |
| DEC-49 | Use Playwright's bundled Chromium for every browser-backed path      | A system Chrome channel is not reproducible or locked | `src/media_quotes/ingestion/browser.py`, `pyproject.toml` | Active; `uv sync --frozen --all-extras --group render` then `uv run playwright install chromium`; Reuters 401 gap remains until a live run proves the route |
| DEC-50 | Preserve surface speaker names alongside normalized full names      | `Peskov said` must verify `Dmitry Peskov` without accepting bare cues | `adapters/html_extractor.py`, `models.py`, `processing/verification.py` | Active; full v3 evaluation passes; byline-as-speaker and bare cues remain invalid |
| DEC-51 | Degrade checked daily live runs with zero relevant quotes            | No-news days are not collection failures; archive evidence stays fail-closed | `ingestion/collect.py`, `pipeline.py`, `processing/audit.py` | Active; feedless sources use `no_daily_feed`; missing coverage or all-mandatory errors still fail |
| DEC-52 | Default OpenRouter completion budget to 4000 tokens                  | Reasoning models need room to emit final structured JSON | `config.py`, `.env.example` | Active; full v3 judge kappa 0.7108 with zero escalations |
| DEC-53 | Allow quarantined quote verification status                         | Reverification must retain unproven quotes without deleting them | `migrations/schema.sql`, `db/repository.py` | Active; idempotent constraint upgrade; scratch restore/reverify passed |
| DEC-54 | Compare restored snapshots before reverification                    | Repair/quarantine changes are expected and must not fail restore integrity | `scripts/ops/backup_restore_rehearsal.ps1` | Active; restored Postgres IDs/content hashes pass before expected quarantine |
| DEC-55 | Run the real restore rehearsal quarterly with scratch cleanup      | Backups are unproven until a repeatable restore succeeds | `scripts/ops/quarterly_restore_rehearsal.py`, `scripts/ops/schedule_restore_rehearsal.ps1` | Approved; local task runs 02:00 on quarter boundaries, next 2027-01-01 |
| DEC-56 | Allow zero-record checks only for disclosed degraded live runs     | No-news days must pass without weakening archive or failed-run gates | `src/media_quotes/orchestration.py` | Active; live + passing audit gates + disclosed gaps required; regression tests pass |
| DEC-57 | Use dashboard.localhost with internal TLS and loopback-only access | The operator does not require public dashboard reachability | `docker/caddy/Caddyfile` | Active; https://dashboard.localhost:8443 returns 200; internal CA is not publicly trusted |

DEC-26 applies only to the proof report. DEC-27 governs the collection pipeline: a live run never
falls back to fixtures. DEC-36 is a retrieval route only; it grants no rights and skips no verification.
DEC-37 delegates each batch to the same `run_historical_backfill` service; it adds no retrieval or
verification path. DEC-38 is the agreed direction, implemented as non-blocking guidance rather than a strict guard:
live CLI paths and in-process materialization still exist, and manual fetch/probe assets are
available in Dagster.

DEC-42 binds each remember-me token to the current password; changing either secret rejects old
cookies. DEC-43 and DEC-44 are tooling-ready but evidence-pending: reverify regenerates derived
artifacts from surviving records, and the scratch rehearsal has not touched a real environment.
DEC-45, DEC-46 and DEC-47 are implemented configuration and locking that still need production
deployment or enablement; DEC-48 leaves the deletion schedule stopped until an operator approves a
tombstone manifest. DEC-49 removes the system-Chrome requirement but does not clear the Reuters 401
gap.

## Referenced checks

| ID | Check | Current state |
| --- | --- | --- |
| CHK-01 | Doctor validates config, registry, schema and versions | Implemented |
| CHK-03 | Gold-set metrics meet the acceptance contract | Synthetic v1/v2, live v2 and live v3 pass |
| CHK-15 | Obsolescence flags have evidence, verdict and SLA | Policy wired; production evidence pending |
| CHK-16 | Backfill estimate, cache and budget controls | Estimate works; three metered runs completed, accuracy pending |
| CHK-17 | Retention, partition, transaction and restore controls | Restore drill passes with an identical exported reference; load and cold-partition checks pending |
| CHK-19 | Rights limits reject over-length or unattributed quotes | Original and translated text enforced |
| CHK-20 | Live validation uses the registered URL and content parser | Regression tests pass; route health varies |
