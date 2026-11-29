# 04 — Repository structure

## Root

```text
README.md                  operator quick start
pyproject.toml             metadata, dependencies and tool configuration
uv.lock                    locked dependency resolution
requirements.txt           generated deployment artifact for Streamlit Cloud
Makefile                   one-command quality gate (`make check`)
docker-compose.yml         local Postgres, OTLP collector, one dagster-daemon and optional Neo4j graph profile
Dockerfile                 image for the Compose dagster-daemon (no webserver or run worker)
docker/postgres-init/      first-boot creation of the separate Dagster instance database
.dockerignore              build-context exclusions for the Dockerfile
otelcol-config.yaml        collector configuration; forwards traces to the managed OTLP exporter
.env.example               operator-facing Settings keys with safe defaults; derived dirs come from OUTPUT_DIR
.env.otel.example          collector-side OTELCOL_* variables; not Settings keys (see 05d)
my_article.html            optional local sample page for test_scraper.py html --html-file
data/                      registry, source configs, topic packs, fixtures and gold sets
docs/                      this document set and the immutable original brief
migrations/schema.sql      single authoritative DDL file
scripts/                   CI, ops, data and diagnostic helpers
src/                       Python application package
tests/                     unit and integration tests
var/output/                generated output root
```

## Scripts

```text
scripts/ci/           check.ps1 (full gate), validate_data.py, check_env_sync.py,
                      check_requirements.py and docs_qa.py
scripts/ops/          run_all.ps1 (thin demo wrapper), manual_validate.ps1, run_dagster.ps1,
                      run_dashboard.ps1, enable_automation.ps1, blob_prune_scheduled.ps1,
                      backup_restore_rehearsal.ps1 (real scratch pg_dump/pg_restore rehearsal),
                      quarterly_restore_rehearsal.py and schedule_restore_rehearsal.ps1
scripts/data/         gold-fixture and topic-matrix generators
scripts/migrations/   repair_speakers.py, retag_provenance.py and retier_exports.py
docker/caddy/       Caddyfile (loopback-only dashboard HTTPS with internal TLS)
scripts/diagnostics/  source_proof.py, test_scraper.py, brute_discover.py and bbc_coverage.py
scripts/setup/        install_check_profile.ps1
scripts/package_evaluator.py  one-off evaluator-pack builder
scripts/source_proof.py, scripts/test_scraper.py   compatibility shims for old import paths
```

Documentation is edited by hand; `python scripts/ci/docs_qa.py` checks links, file paths and
doc/code drift. It runs in both `make check` and `scripts/ci/check.ps1`, and can also be run alone.

## Application package

```text
src/media_quotes/
├── adapters/               feed sitemap/RSS parsers, HTML/PDF extraction and blob cache
├── ai/                     LLM boundary, cache, metering, judge, translation, language and quote audit
├── cli/                    argument parsing and command handlers
├── db/                     engine, advisory locks (locking.py), table definitions and repository writes
├── governance/             evaluation, gold sets, relevance, rights, restore and blob pruning
├── graph/                  optional Neo4j projection and GraphRAG protocol
├── ingestion/              neutral collection service, fetch policy, live collection, archive,
│                           admission, dated-sitemap walk and opt-in Playwright browser
├── processing/             extraction, verification, curation, digest and export
├── risk_controls/          obsolescence review, budget gate and retention policy
├── validation/             registry, schema and export validation
├── pipeline.py             daily pipeline shared by CLI and Dagster
├── orchestration.py        Dagster assets, checks, jobs and schedules
├── dashboard.py            read-only Streamlit dashboard
├── batch.py                OpenRouter Batch request construction
├── batch_runner.py         OpenRouter Batch submit/poll wrapper
├── bootstrap.py            idempotent schema and registry bootstrap
├── config.py               settings, pinned defaults and path resolution
├── context_pack.py         deterministic evidence packs for review and audit
├── enums.py                canonical enum values and allowed sets
├── exceptions.py           domain exceptions shared across layers
├── models.py               strict boundary models for verification and export
├── observability.py        structured logging and optional distributed tracing
├── registry.py             source registry validation and Postgres sync
├── source_configs.py       per-source JSON configs and CSV mirror
├── source_topics.py        approved discovery routes per source
├── text_utils.py           text normalisation and safe-id helpers
├── topics.py               topic packs and relevance rules
├── __main__.py             `python -m media_quotes` entry point
└── py.typed                PEP 561 typed-package marker

## Generated output

```text
var/output/digests/    daily Markdown, with fixtures/ and runs/<scope>/ trees
var/output/quotes/     daily JSONL exports
var/output/audit/      audit JSON/Markdown and review queues
var/output/logs/       one JSONL log file per run
var/output/raw/        downloaded HTML blobs
var/output/proof/      per-source proof reports
var/dagster/           Dagster home set by scripts/ops/run_dagster.ps1
```

Dagster falls back to `~/.dagster` when `DAGSTER_HOME` is unset; set an absolute `DAGSTER_HOME`
pointing at `var/dagster` to use the repository's instance config. `mq doctor` reports the home
Dagster will actually use.

## Placement rules

- Business logic belongs in `src/media_quotes/`, with a unit test.
- Keep shared primitives and entry points flat at the package root; group domain logic into subpackages.
- Schema changes go in `migrations/schema.sql`; `mq bootstrap` applies it idempotently.
- Runtime output belongs under `var/output/`, never inside the source package.
- Canonical daily files belong to a complete `live_feed` run; partial runs use `runs/<scope>/`.
- Canonical values live in `enums.py`; do not duplicate them as literals.
- Keep modules single-purpose; split only on independent change reasons.
