# Scripts

Scripts are grouped by purpose. All paths are relative to the repository root.

- `ci/` contains the quality gates.
- `ops/` contains durable operator workflows and launchers.
- `diagnostics/` contains focused read-only or evidence-producing diagnostics.
- `data/` contains deterministic fixture and gold-set generators.
- `migrations/` contains one-off repairs; they are plan-only unless `--execute` is passed.
- `deliverables/` is reserved for one-off evaluator/package builders.
- `setup/` contains one-time machine setup.

The top-level `scripts/source_proof.py` and `scripts/test_scraper.py` files are compatibility
shims for the implementations under `diagnostics/`.

## `ci/` — quality gates and validation

| Script | Flags | Purpose |
|---|---|---|
| `check.ps1` | none | Full Windows gate: env/data/docs, Ruff, mypy, basedpyright, both evals, coverage, build, smoke, requirements |
| `check_env_sync.py` | none | Validate `.env.example` and local `.env` against `Settings` |
| `check_requirements.py` | none | Compare tracked `requirements.txt` with a fresh locked `uv export` |
| `docs_qa.py` | `--root PATH` | Validate documentation links, paths, structure, commands and flags |
| `validate_data.py` | none | Validate registry, schema and derived data; this is the data-only subset of `mq doctor` |

`make check` and `scripts/ci/check.ps1` run the same gate steps.

## `ops/` — operator workflows

| Script | Parameters | Purpose |
|---|---|---|
| `run_all.ps1` | `-Date`, `-SkipCI`, `-LaunchDashboard` | Thin demo wrapper around CI, bootstrap, manual validation, evals when CI is skipped, Dagster materialization and the dashboard launcher |
| `manual_validate.ps1` | `-Date` required, `-DryRun` | Validate, doctor, fixture run with local inference, then audit |
| `run_dagster.ps1` | none | Pin `DAGSTER_HOME` to `var/dagster` and start the Dagster UI/daemon |
| `enable_automation.ps1` | `-EnableSchedules`, `-EnableSensor` | Load `.env`, then start the daily schedule and review sensor only when the matching effective flag and switch are present; tier and blob-prune schedules need UI/CLI activation |
| `blob_prune_scheduled.ps1` | `-Tombstones PATH` required, `-Execute`, `-DryRun` | Plan by default; require `-Execute` for deletion; refuse missing/empty tombstone files |
| `run_dashboard.ps1` | Streamlit pass-through args | Warn about a missing password, then start Streamlit on `127.0.0.1` |

Everything else is a direct `mq` command documented in
[05 — Command reference](../docs/05-command-reference.md). `mq dashboard` and `mq dagster` only
print guidance; the PowerShell launchers above actually start processes.

## `diagnostics/` — focused diagnostics

| Script | Flags / subcommands | Default and side effects |
|---|---|---|
| `test_scraper.py` | `demo`, `validate`, `feed`, `html`, `rss`, `sitemap`, `live`, `sample` | No args runs the offline demo; network only for `feed` and `live` |
| `source_proof.py` | `--live`, `--source ID`, `--sample ID=PATH`, `--url ID=URL`, `--topic`, `--limit`, `--out` | Offline fixtures by default; `--limit` requires `--live` |
| `brute_discover.py` | `--source-id`, `--url-template`, `--from`, `--to`, `--path-prefix`, `--limit`, `--topic`, `--out`, `--execute` | Dry-run by default; `--execute` requires an approved brute route with the same topic and URL template |
| `bbc_coverage.py` | `--from`, `--to`, `--out`, `--self-check` | Normal mode reads local artifacts and Postgres; `--self-check` is parser-only |

Canonical `test_scraper.py` examples:

```powershell
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py validate --source-id bbc
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py validate --all-sources --live-routes
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py feed --source-id bbc --limit 2
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py html --source-id guardian --html-file my_article.html
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py rss --rss-file data/samples/sample_feed.xml
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py sitemap --sitemap-file data/samples/sample_sitemap.xml
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py live --source-id guardian --url https://example.invalid/article
.\.venv\Scripts\python.exe scripts/diagnostics/test_scraper.py sample --write-sample var/test-output/samples/article.html
```

`validate` also accepts `--source-topics-csv` and `--topic-rules`. `demo`, `feed`, `html`, `rss`,
`sitemap` and `live` accept `--topic` or `--all-topics`, never both.

## `data/` — deterministic generators

| Script | Flags | Output |
|---|---|---|
| `generate_gold_fixtures.py` | `--check` | `data/fixtures/` and `data/gold_set/synthetic-v1.json`; `--check` writes nothing |
| `generate_topic_matrix.py` | `--check` | HTML topic fixtures and `data/gold_set/synthetic-v2.json`; `--check` writes nothing |

## `migrations/` — one-off repairs

These are historical maintenance tools, not part of the daily command surface.

| Script | Flags | Behaviour |
|---|---|---|
| `repair_speakers.py` | `--execute` | Preview by default; connects to Postgres even in preview; `--execute` clears rejected speakers and writes audit events |
| `retag_provenance.py` | `--execute` | Plan by default; retires legacy `live_bing` tags and merges review queues only with `--execute` |
| `retier_exports.py` | `--execute` | Plan by default; rewrites stored `source_tier` values only with `--execute` |

## One-off deliverable and setup tools

| Script | Flags | Purpose |
|---|---|---|
| `package_evaluator.py` | `--start`, `--end`, `--topic`, `--output`, `--database-dump` | Build and hash a live-feed evaluator pack from Postgres |
| `setup/install_check_profile.ps1` | none | Add a `check -Path` function to Windows PowerShell profiles |
