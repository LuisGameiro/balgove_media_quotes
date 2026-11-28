# 09 — Review required

This is the operator review register. It lists decisions that cannot be made safely from code alone:
rights, human labels, deployment secrets, production rehearsals and policy choices. Items marked
**Deferred** are deliberately unchanged. Items marked **Open** need a decision before the next
implementation step.

## Decisions already recorded

- `live-feed-v3` is approved: 32 real articles, 47 human-approved quote labels, seven non-relevant
  controls, three negatives and three obsolete IDs. All acceptance checks pass.
- Human first-hand sign-off is recorded for the 12 enabled sources. TASS, Xinhua and Global Times
  remain `claim_only=true`.
- AP, Anadolu and Yonhap are Tier 5. AP awaits counsel review; Anadolu and Yonhap are blocked after
  failed canaries. Anadolu's duplicate `Transfer-Encoding` fetch failure is fixed by requesting
  identity encoding.
- Dagster instance storage uses a separate Postgres `dagster` database. The launcher scripts export
  `.env` values. The shared collection concurrency limit is 1.
- The 2026-11-27..28 canary produced 20 quotes: Kyiv Independent 8, The Hindu 6, The Indian Express 6,
  Anadolu 0 and Yonhap 0.

## Decision register

| ID | Decision | State | Recommendation | Evidence |
| --- | --- | --- | --- | --- |
| RV-01 | Sign off the completed 57-day backfill: 1,200 quotes, 429 gaps, zero fatal discovery issues | Deferred | Accept the evidence with disclosed gaps, or order a fresh run | `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md` |
| RV-02 | Decide strictness for guarding `mq run --live`, `mq fetch --live`, live CLI backfills and live source actions | Deferred | Guard all live CLI paths in production while keeping a local opt-in; do not remove CLI paths yet | [06 — What is left](06-whats-left.md#fr-23b--dagster-only-live-control-plane) |
| RV-03 | Confirm whether Tier 2 and Tier 3 Dagster schedules should remain running | Open | Keep them only if source coverage and rights are approved; otherwise stop them in the UI | `src/media_quotes/orchestration.py`, Dagster **Automation** |
| RV-04 | AP counsel review and HTTP 401 remediation | Deferred | Keep Tier 5 and disabled until rights and full-text access are proven | `data/sources/ap.json`, [03 — Sources](03-sources.md) |
| RV-05 | Provide a Guardian API key and licensed NYT full-text route | Deferred | Keep Guardian RSS and NYT partial until credentials or a licensed route exist | [03 — Sources](03-sources.md) |
| RV-06 | Supply a licensed Reuters daily endpoint or authorised samples | Deferred | Keep the browser backfill route and disclose the daily gap until supplied | [03 — Sources](03-sources.md) |
| RV-07 | Re-canary Anadolu after the identity-encoding fix, then decide whether to re-enable | Open | Run a fresh two-day canary first; keep Tier 5 until it produces verified quotes | `data/sources/anadolu.json`, canary manifest in `var/output/audit/backfills/` |
| RV-08 | Fix Yonhap's zero-quote canary, then decide whether to re-enable | Open | Keep Tier 5 until a canary produces verified quotes; review route and topic yield | `data/sources/yonhap.json`, canary manifest in `var/output/audit/backfills/` |
| RV-09 | Translation-rights sign-off for non-English routes: Le Monde/fr, Ukrainska Pravda/uk, Suspilne/uk, RIA/ru | Open | Approve per route before collection; original text stays verbatim and English goes in a separate field | [03 — Sources](03-sources.md#other-sources-and-languages) |
| RV-10 | Expand the three confirmed obsolete labels into a larger held-out set | Open | Supply human labels; do not invent or auto-confirm obsolete IDs | [05c — Governance](05c-governance.md#review) |
| RV-11 | Add an approved quote to Le Monde or Suspilne | Optional | Only if broader gold-set coverage is wanted; governance already passes | `data/gold_set/live-feed-v3-review.md` |
| RV-12 | Decide whether pending obsolescence proposals persist with `is_obsolete=false` before sign-off | Open | Keep proposals stored but excluded until human verdict, unless you require deletion | [05c — Governance](05c-governance.md#review) |
| RV-13 | Deploy the dashboard with password secret and HTTPS reverse proxy | Open | Deploy behind HTTPS with real access control; keep it read-only | [05d — Operations](05d-operations.md) |
| RV-14 | Accept or close the `quote_html` formatting gap for text-only live extraction | Open | Document the gap for now; code capture only if rendered formatting is required | [06 — What is left](06-whats-left.md#out-3-and-q-4--dashboard-and-quality) |
| RV-15 | Prove real-source cleaning, relevance and metadata accuracy, plus a live load test with no transaction over 60 seconds | Open | Run in staging with production-like export volume | [08 — Capabilities and operations](08-capabilities-and-operations.md) |
| RV-16 | Perform full backup/restore and quarterly restore-drill rehearsals | Open | Schedule a real rehearsal; the workspace drill used an identical copied reference | `mq maintenance restore-drill --provenance live_feed` |
| RV-17 | Provision a durable production OTLP exporter | Open | Deploy the collector and durable exporter before treating traces as production evidence | `docker-compose.yml`, `OTEL_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT` |
| RV-18 | Approve multi-host Dagster operation design | Open | Keep single-host for now; use distributed locking or Postgres-backed manifests before multiple hosts | `var/dagster/dagster.yaml`, [06 — What is left](06-whats-left.md#production-operations) |
| RV-19 | Authorise `scheduled_blob_prune` with `execute: true` and a tombstone manifest | Open | Keep plan-only until an operator supplies a reviewed tombstone manifest and explicitly approves deletion | `scheduled_blob_prune_job`, `scripts/ops/blob_prune_scheduled.ps1` |

## Review commands

Run these before deciding:

```bash
mq eval --gold-set live-feed-v3 --full
mq dagster
mq doctor
mq maintenance review --action list
python scripts/ci/validate_data.py
python scripts/ci/docs_qa.py
```

For rights and source-state review:

```bash
mq sources --action list
mq sources --action probe --source-id anadolu --live
mq sources --action probe --source-id yonhap --live
```

Probes do not grant rights and must not be treated as approval.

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
