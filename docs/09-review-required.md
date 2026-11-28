# 09 — Review required

This is the operator review register. It lists decisions that cannot be made safely from code alone:
rights, human labels, deployment secrets, production rehearsals and policy choices. Items marked
**Deferred** are deliberately unchanged. Items marked **Open** need a decision before the next
implementation step.

## Decisions already recorded

- `live-feed-v3` remains approved: 32 real articles, 47 human-approved quote labels, seven
  non-relevant controls, three negatives and three obsolete IDs. The Anadolu article and its two
  approved labels remain in the gold set; its config is archived for evaluation only. The approved
  historical run passed, but a fresh offline lane rerun on 2026-11-28 remains red under RV-20.
- Human first-hand sign-off is recorded for the 12 enabled sources. TASS, Xinhua and Global Times
  remain `claim_only=true`.
- The active registry now has 26 sources. Anadolu is retired from collection and archived under
  `data/retired_sources/`; Yonhap is deleted. AP remains Tier 5 and disabled pending counsel review.
- Translation rights were approved on 2026-11-28 for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk
  and RIA/ru. Original text stays verbatim and English is stored separately. `TRANSLATION_MODE=off`
  remains a separate runtime choice.
- Tier 2 and Tier 3 Dagster schedules are confirmed to remain running. All schedules and the review
  sensor are currently `RUNNING`, but the latest 12:00 UTC Tier-1 live run failed with zero quotes
  (RV-21); the next Tier-1 schedule is 18:00 UTC.
- Live CLI commands remain available and print a non-blocking recommendation to use Dagster.
- Dagster instance storage uses a separate Postgres `dagster` database. The launcher scripts export
  `.env` values. The shared collection concurrency limit is 1.
- Re-running the backfill does not delete existing articles: completed days are skipped and
  `--retry-empty` only re-enters days recorded as empty. The 57-day backfill sign-off remains deferred.
- RV-10 review is complete for all five live flags: the three confirmed labels remain confirmed,
  and the operator rejected `Q-20261126-0343` and `Q-20261126-6050` as non-superseding same-interview
  pairs. Gold-set IDs and thresholds are unchanged.
- The 2026-11-27..28 canary produced 20 quotes: Kyiv Independent 8, The Hindu 6, The Indian Express 6,
  Anadolu 0 and Yonhap 0. This is retained as historical evidence, not active source state.

## Decision register

| ID | Decision | State | Recommendation | Evidence |
| --- | --- | --- | --- | --- |
| RV-01 | Sign off the completed 57-day backfill: 1,200 quotes, 429 gaps, zero fatal discovery issues | Deferred | Accept the evidence with disclosed gaps, or order a fresh run; rerunning does not delete existing articles | `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md` |
| RV-02 | Decide strictness for guarding `mq run --live`, `mq fetch --live`, live CLI backfills and live source actions | Approved | Keep CLI paths available and print soft Dagster guidance | `src/media_quotes/cli/app.py`, [06 — What is left](06-whats-left.md#fr-23b--dagster-only-live-control-plane) |
| RV-03 | Confirm whether Tier 2 and Tier 3 Dagster schedules should remain running | Confirmed | Keep both schedules running | `src/media_quotes/orchestration.py`, Dagster **Automation** |
| RV-04 | AP counsel review and HTTP 401 remediation | Deferred | Keep Tier 5 and disabled until rights and full-text access are proven | `data/sources/ap.json`, [03 — Sources](03-sources.md) |
| RV-05 | Provide a Guardian API key and licensed NYT full-text route | Deferred | Keep Guardian RSS and NYT partial until credentials or a licensed route exist | [03 — Sources](03-sources.md) |
| RV-06 | Supply a licensed Reuters daily endpoint or authorised samples | Deferred | Keep the browser backfill route and disclose the daily gap until supplied | [03 — Sources](03-sources.md) |
| RV-07 | Decide whether to re-canary or delete Anadolu | Approved — retired | Remove from active collection and routes; archive the config only for approved v3 evaluation | `data/retired_sources/anadolu.json`, `data/gold_set/live-feed-v3-review.md` |
| RV-08 | Decide whether to fix or delete Yonhap | Approved — deleted | Remove the source config, routes and synthetic fixtures | Canary manifest in `var/output/audit/backfills/` |
| RV-09 | Translation-rights sign-off for Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk and RIA/ru | Approved | Preserve original text and store English separately; runtime translation still requires `TRANSLATION_MODE=translate` | Four route configs in `data/sources/`, [03 — Sources](03-sources.md#other-sources-and-languages) |
| RV-10 | Expand the three confirmed obsolete labels into a larger held-out set | Reviewed — expansion open | Both same-interview false positives were rejected by the operator; reconcile canonical IDs and obtain more human labels before expanding | [09a — Obsolescence review](09a-obsolescence-review.md) |
| RV-11 | Add an approved quote to Le Monde or Suspilne | Optional | Only if broader gold-set coverage is wanted; this does not close RV-20 | `data/gold_set/live-feed-v3-review.md` |
| RV-12 | Decide whether pending obsolescence proposals persist with `is_obsolete=false` before sign-off | Open | Keep proposals stored but excluded until human verdict, unless deletion is required | [05c — Governance](05c-governance.md#review) |
| RV-13 | Deploy the dashboard with password secret and HTTPS reverse proxy | Open | Deploy behind HTTPS with real access control; keep it read-only | [05d — Operations](05d-operations.md) |
| RV-14 | Accept or close the `quote_html` formatting gap for text-only live extraction | Open | Document the gap for now; code capture only if rendered formatting is required | [06 — What is left](06-whats-left.md#out-3-and-q-4--dashboard-and-quality) |
| RV-15 | Prove real-source cleaning, relevance and metadata accuracy, plus a live load test with no transaction over 60 seconds | Open | Run in staging with production-like export volume | [08 — Capabilities and operations](08-capabilities-and-operations.md) |
| RV-16 | Perform full backup/restore and quarterly restore-drill rehearsals | Open | Schedule a real rehearsal; the workspace drill used an identical copied reference | `mq maintenance restore-drill --provenance live_feed` |
| RV-17 | Provision a durable production OTLP exporter | Open | Deploy the collector and durable exporter before treating traces as production evidence | `docker-compose.yml`, `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` |
| RV-18 | Approve multi-host Dagster operation design | Open | Keep single-host for now; use distributed locking or Postgres-backed manifests before multiple hosts | `var/dagster/dagster.yaml`, [06 — What is left](06-whats-left.md#production-operations) |
| RV-19 | Authorise `scheduled_blob_prune` with `execute: true` and a tombstone manifest | Open | Keep plan-only until an operator supplies a reviewed tombstone manifest and explicitly approves deletion | `scheduled_blob_prune_job`, `scripts/ops/blob_prune_scheduled.ps1` |
| RV-20 | Resolve the current offline v3 evaluation regression before claiming governance passes | Open — blocker | Resolve name-bearing attribution clauses to the full speaker (`Peskov said` → `Dmitry Peskov`); bare `said` and byline-as-speaker remain invalid. Preserve all 47 labels and every threshold | `var/output/audit/eval-live-feed-v3.json`, `src/media_quotes/processing/verification.py:84-91,139-163` |
| RV-21 | Restore successful scheduled Tier-1 live collection | Open — blocker | Skip feedless sources without a collector exception; decide whether checked-but-zero relevant mandatory quotes should fail or degrade; then prove the next scheduled run | Dagster run `e7e1b0a4-0bdd-4ced-b47b-70ddeede17e6`, `var/output/audit/runs/live-t1/audit-2026-11-28.json` |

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
