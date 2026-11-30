# Manual validation checklist

Use this to validate the repository by hand, from a clean checkout. Commands assume the
repository root as the working directory. `mq` is the installed entry point; substitute
`python -m media_quotes` when working from the virtual environment. Pin a report date
(these examples use `2026-11-23`) so results are reproducible.

Read each line before running it. Anything containing `--execute`, `--live`, `--apply`,
`--allow-paid`, `--allow-legacy-retag`, or `purge-fixtures` is mutating, destructive, or
billable. The command reference in [05 — Command reference](05-command-reference.md) is
the source of truth for flags; this file is a validation runbook, not a second reference.

## 0. Setup and smoke

uv sync --frozen --all-extras
mq --help
mq version
mq doctor
mq preflight --no-probe
mq dagster
mq dashboard

`version` prints manifest hashes including the registry, sections, topic rules and topic
pack. `dagster` and `dashboard` print guidance only: neither starts a server.

## 1. Offline pipeline (no services, no model spend)

mq run --date 2026-11-23
mq run --date 2026-11-23 --verbose
mq run --date 2026-11-23 --topic ukraine-war
mq run --date 2026-11-23 --topic ai-policy
mq run --date 2026-11-23 --tier 1
mq run --date 2026-11-23 --inference offline
mq run --date 2026-11-23 --run-id manual-check-1
mq audit run --date 2026-11-23
mq audit run --date 2026-11-23 --provenance fixture --out var/test-output/manual-audit
mq digest --date 2026-11-23
mq export --date 2026-11-23
mq export --date 2026-11-23 --context var/test-output/context.json --max-tokens 2000
mq logs --run-id manual-check-1
mq topics --action list
mq topics --action show --topic ukraine-war
mq sources --action list
mq sources --action list --tier 2 --rights-status license_held
mq eval --gold-set synthetic-v1
mq eval --gold-set synthetic-v2 --split test
mq eval --gold-set synthetic-v1 --full

Expected fixture-scope artifacts:

var/output/digests/fixtures/2026-11-23.md
var/output/quotes/fixtures/quotes-2026-11-23.jsonl
var/output/audit/fixtures/audit-2026-11-23.md

`eval --full` must fail closed when held-out labels are absent.

## 2. Safety gates (verify refusal, not success)

mq fetch --date 2026-11-23 --source-id ap
mq backfill --from 2026-11-23 --to 2026-11-23 --max-cost 0
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --allow-paid
mq maintenance prune --tombstones var/test-output/tombstones.txt
mq maintenance purge-fixtures
mq maintenance reverify
mq maintenance retention
mq maintenance review --action list

The second backfill must be refused because `--allow-paid` requires a positive
`--max-calls`. Prune and purge-fixtures must be no-ops without `--execute`. Reverify must
only plan and must write quarantine files without changing kept exports.

## 3. Mutating and paid commands (explicit intent only)

mq fetch --date 2026-11-23 --source-id ap --live
mq run --date 2026-11-23 --from-blobs
mq run --date 2026-11-23 --live
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --from-blobs
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --live --retry-empty
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --retry-partial --source-id ap
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --browser
mq backfill --from 2026-11-23 --to 2026-11-23 --execute --allow-paid --max-calls 5 --max-cost 1
mq audit quotes --date 2026-11-23 --execute --max-cost 1 --source-id ap
mq audit data --date 2026-11-23 --execute --apply --max-cost 1
mq batch --requests var/test-output/requests.json --max-cost 1 --execute
mq batch --status STATUS_ID
mq batch --status STATUS_ID --apply
mq preflight --llm-chat-probe
mq maintenance prune --tombstones var/test-output/tombstones.txt --execute --ack-no-references
mq maintenance purge-fixtures --execute
mq maintenance reverify --execute
mq bootstrap --allow-legacy-retag

`purge-fixtures --execute` is irreversible. `--allow-legacy-retag` is a destructive
one-time migration for old `live_bing` provenance.

## 4. Postgres and Docker

docker compose up -d --wait postgres
docker compose --profile graph up -d
mq bootstrap
mq export --date 2026-11-23 --from-db
mq maintenance restore-drill --date 2026-11-23 --from-db --reference var/test-output/reference.jsonl
mq maintenance review --action seed --provenance live_feed
mq maintenance review --action decide --quote-id Q-20261123-0001 --verdict confirmed --reason-code human-review

Set `PERSIST_TO_POSTGRES=true` before commands expected to write to Postgres, and set
`POSTGRES_PASSWORD` before the first volume creation.

## 5. Neo4j graph

mq graph status
mq graph init
mq graph sync --date 2026-11-23 --from-db --topic ukraine-war
mq graph sync --date 2026-11-23 --from-db --include-fixtures
mq graph lineage --quote-id Q-20261123-0001
mq graph speaker --name "Jane Doe"
mq graph divergence --section other
mq graph context --section other --max-tokens 2000 --limit 10

Fixture-stamped records must be skipped unless `--include-fixtures` is passed. Graph
status and error output must show a credential-free URI.

## 6. Dagster

Set `DAGSTER_HOME` to `var/dagster` before any materialization. Never run a host
`dagster dev` against the same instance database as the Compose daemon.

uv run dagster asset list -m media_quotes.orchestration
uv run dagster asset materialize -m media_quotes.orchestration --select daily_quotes_digest --partition 2026-11-23
uv run dagster asset materialize -m media_quotes.orchestration --select "gold_set_evaluation,retention_readiness_report"
uv run dagster asset materialize -m media_quotes.orchestration --select archive_backfill -c var/backfill.yaml
uv run dagster job list -m media_quotes.orchestration
uv run dagster job execute -m media_quotes.orchestration -j governance_audit_job
uv run dagster schedule list -m media_quotes.orchestration
uv run dagster sensor list -m media_quotes.orchestration
uv run dagster schedule start daily_digest_schedule -m media_quotes.orchestration
uv run dagster schedule stop daily_digest_schedule -m media_quotes.orchestration
uv run dagster sensor start review_queue_sla_sensor -m media_quotes.orchestration
uv run dagster sensor stop review_queue_sla_sensor -m media_quotes.orchestration
uv run dagster dev -m media_quotes.orchestration

All schedules and the sensor start STOPPED in code. `dagster asset materialize` executes
in-process and is not daemon-managed; use the UI for supervised runs.

## 7. Dashboard

uv run streamlit run src/media_quotes/dashboard.py --server.address 127.0.0.1

Check the overview, quote browsing, collected articles, coverage table, database
summary, Neo4j status with redacted URI, and the eight-hour session lockout.

## 8. Scripts and release rehearsal

powershell -ExecutionPolicy Bypass -File scripts/ci/check.ps1
powershell -ExecutionPolicy Bypass -File scripts/ops/run_all.ps1
powershell -ExecutionPolicy Bypass -File scripts/ops/run_dagster.ps1
powershell -ExecutionPolicy Bypass -File scripts/ops/enable_automation.ps1
powershell -ExecutionPolicy Bypass -File scripts/ops/backup_restore_rehearsal.ps1
python scripts/ops/quarterly_restore_rehearsal.py
python scripts/ci/check_env_sync.py
python scripts/ci/validate_data.py
python scripts/ci/docs_qa.py
python scripts/ci/check_requirements.py

The first command is the single quality gate: format, lint, mypy, basedpyright, both
offline gold-set evaluations, pytest with the coverage floor, build, CLI smoke and
requirements freshness.

## 9. Hidden legacy aliases

These spellings are rewritten before parsing and must keep working:

mq validate
mq audit-quotes
mq audit-data
mq review
mq blob-prune
mq retention
mq restore-drill
mq audit --date 2026-11-23
