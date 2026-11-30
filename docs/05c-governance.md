# 05c — Governance

Developer guide for governing stored records: gold-set evaluation, `maintenance review`, `maintenance retention`,
`maintenance restore-drill`, `maintenance prune`, `maintenance purge-fixtures` and the `graph` projection. Acquisition and output
paths are in [05a — Basic run](05a-basic-run.md).

## Gold-set evaluation

Dagster defaults to the approved `live-feed-v3` set with `full: true`. It references 32 real
articles across ten sources, 47 human-approved quote labels, seven non-relevant controls, three
real negatives and three human-confirmed obsolete IDs. Full evaluation can still fail on measured
quality thresholds; those failures are intentional. See
[the review record](../data/gold_set/live-feed-v3-review.md) for the approval history. Run the
command below for current measured results.

Blob evaluation replays rights-cleared cached articles with evaluation-only source metadata. This
lets disabled or retired sources count against their approved labels without changing the active
registry, enabling live collection or granting translation rights. Topic rule 1.3.1 passes all v3
topic labels: exclusions in titles/URLs reject, while body-only exclusions remain uncertain. RV-20's
extraction regression is closed: the offline lane rerun measures `article_recall=0.92`,
quote/span/metadata/category accuracy `1.0`, section accuracy `0.9787`, and speaker accuracy
`0.7872` (informational). The paid-judge run recorded kappa `0.7108`, zero escalations and obsolete
precision `1.0`; the offline gate disables the judge and does not reproduce those two checks. Two
relevant articles still have no approved quote labels, which is optional coverage expansion.

```bash
uv run python -m media_quotes eval --gold-set live-feed-v3 --full
# Deterministic regression only; not production evidence:
uv run python -m media_quotes eval --gold-set synthetic-v1
```

Dagster UI run config for the evaluation asset:

```yaml
ops:
  gold_set_evaluation:
    config:
      gold_set: live-feed-v3
      full: true
```

## Review

`maintenance review` lists or decides obsolescence flags. `--action` is `list`, `decide` or `seed`; a decision
uses `--quote-id`, `--verdict` (`confirmed`, `rejected`, `escalated`) and `--reason-code`.

```bash
uv run python -m media_quotes maintenance review --action list
uv run python -m media_quotes maintenance review --action decide --quote-id Q-20261123-001 --verdict confirmed
```

Proposals need held-out human labels and a proven 24-hour SLA before production thresholds. The
review SLA sensor is off by default; see [05d — Operations](05d-operations.md#dagster-automation).

A daily run re-reads review flags under the queue lock immediately before persistence, so a verdict
made during digest rendering is not overwritten. If `review --action decide` wrote the queue file
but its Postgres write failed, repeating the same decision repairs the database instead of raising.
Backfilling an older report date never turns a confirmed, hidden quote back on: the hold is checked
against the real clock and an existing hidden flag is never downgraded.

## Retention

`maintenance retention` prints the observed-month retention and lock-readiness plan. It is a report, not a
deletion step.

```bash
uv run python -m media_quotes maintenance retention
```

## Restore drill

`maintenance restore-drill` compares two derived exports by quote id and content hash. `--reference` selects the
reference export and `--provenance` tags the reconstruction.

```bash
uv run python -m media_quotes maintenance restore-drill --provenance live_feed
```

There is no downgrade migration: apply `migrations/schema.sql` with `mq bootstrap` to a restored
database, then run the drill. Add `--allow-legacy-retag` only when the restored database still has
`live_bing` rows that must be converted.

`restore-drill` compares derived exports by default; `--from-db` compares restored Postgres records.
It does **not** restore a database. For a genuine backup/restore rehearsal, use
`scripts/ops/backup_restore_rehearsal.ps1`: it pg_dumps the production `DATABASE_URL`, pg_restores into
an **empty, distinct** scratch database, runs `bootstrap`, `doctor`, `restore-drill --from-db`, and
only then `reverify --execute`. It refuses a scratch database that shares the production
host/port/database name or is non-empty, redacts URLs from logs, and keeps legacy `live_bing` retagging
opt-in via `-AllowLegacyRetag`. Native client tools are required unless `-PostgresClientImage` is
supplied. Operator evidence records a successful Postgres 16 rehearsal on 2026-11-28.

The quarterly runner and Windows registration script are documented in
[05d — Operations](05d-operations.md#backup-and-restore-rehearsal).

## Blob prune

`maintenance prune` removes old blobs only when a tombstone file is supplied. `--tombstones PATH` is
required; without `--execute` it only plans.

```bash
uv run python -m media_quotes maintenance prune --tombstones var/tombstones.json
uv run python -m media_quotes maintenance prune --tombstones var/tombstones.json --execute
```

`--execute` also refuses an empty manifest, a missing Postgres reference verification, or a nonzero
maintenance exit. Offline runs use the shared `<OUTPUT_DIR>/artifacts.lock` file lock instead of the
Postgres advisory lock, so a concurrent fixture replay cannot read a blob being removed.

Two Dagster schedules exist but are **STOPPED by default** and are not started by
`enable_automation.ps1`: `daily_blob_prune_plan_schedule` at 04:30 UTC (plan only) and
`weekly_blob_prune_execute_schedule` at Monday 05:00 UTC (deletion). Both read
`<OUTPUT_DIR>/tombstones.json` (`<OUTPUT_DIR>` defaults to `var/output`). An operator must review the
manifest and start them explicitly in the UI or CLI before any scheduled deletion; the standalone
`scripts/ops/blob_prune_scheduled.ps1` helper remains available.

## Purge fixtures

`maintenance purge-fixtures` is a preview-first, **irreversible** cleanup of fixture rows from Postgres and the
derived Neo4j projection. Without `--execute` it only prints a JSON plan; `--execute` really deletes
fixture classifications, obsolescence flags, quotes, articles and digests (plus their matching
`Quote` nodes). It never touches audit events, sources, pipeline runs or live-feed rows.

```bash
uv run python -m media_quotes maintenance purge-fixtures
uv run python -m media_quotes maintenance purge-fixtures --execute
```

The plan counts rows before anything is deleted and reports Postgres/Neo4j availability in the same
JSON report. If Postgres is unavailable the plan still prints, but `--execute` fails. Postgres is
authoritative and is committed first; graph nodes are deleted afterwards using fixture quote ids
read from Postgres. A graph failure is reported as a partial failure and can be repaired by a later
graph sync; it no longer leaves the database claiming rows already removed from the graph. Because
the purge cannot be undone, take a backup before running `--execute`.

## Graph

The graph is an optional, derived Neo4j projection; Postgres stays authoritative. Enable it with
`SYNC_TO_NEO4J=true` and start the Compose `graph` profile (or point `NEO4J_URI` at an external
instance). With sync enabled a projection failure fails the Dagster asset; with sync disabled no
projection is attempted.

Postgres and JSONL sync exclude fixture-stamped quotes by default. Fixture exports can still be
projected explicitly for offline work; all Quote nodes carry `provenance`, and analytical queries
and GraphRAG context packs exclude fixtures. `mq graph sync --include-fixtures` is required to allow
fixture records from either Postgres or a local JSONL export. `graph status` reports the latest
non-fixture projection scope with its run id, counts, skipped fixtures, and errors; old singleton
metadata is ignored and removed on the next sync. Each MERGE batch is one managed write transaction.

```bash
uv sync --frozen --all-extras
uv run python -m media_quotes graph init
uv run python -m media_quotes graph status
uv run python -m media_quotes graph sync --from-db
uv run python -m media_quotes graph lineage --quote-id Q-20261123-001
uv run python -m media_quotes graph speaker --name "Example Speaker"
uv run python -m media_quotes graph divergence --section world
uv run python -m media_quotes graph context --max-tokens 4000
```

`graph context` is a bounded GraphRAG context pack; `--section` and `--limit` narrow it. Settings are
in [05 — Command reference](05-command-reference.md#configuration).

## Next

See [05b — Collection](05b-collection.md) for how records are acquired and
[05d — Operations](05d-operations.md) for services and automation.
