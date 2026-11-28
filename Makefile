# One-command quality gate: docs/02-architecture.md and README "Quick start".
.PHONY: help env-sync validate-data docs-qa format-check format lint mypy basedpyright typecheck eval test coverage build smoke requirements-check check clean

PYTHON ?= python

help:
	@echo "Targets: env-sync validate-data docs-qa format lint mypy basedpyright eval coverage build smoke requirements-check check clean"

env-sync:
	$(PYTHON) scripts/ci/check_env_sync.py

validate-data:
	$(PYTHON) scripts/ci/validate_data.py

docs-qa:
	$(PYTHON) scripts/ci/docs_qa.py

format-check:
	$(PYTHON) -m ruff format --check .

format:
	$(PYTHON) -m ruff format .

lint:
	$(PYTHON) -m ruff check .

mypy:
	$(PYTHON) -m mypy --strict src/

basedpyright:
	$(PYTHON) -m basedpyright

typecheck: mypy basedpyright

# Eval runs fully offline: a local .env must not enable Postgres/Neo4j or a paid provider.
EVAL_ENV = LLM_PROVIDER=local AI_JUDGE_MODE=off TRANSLATION_MODE=off PERSIST_TO_POSTGRES=false SYNC_TO_NEO4J=false
eval:
	$(EVAL_ENV) $(PYTHON) -m media_quotes eval --gold-set synthetic-v1
	$(EVAL_ENV) $(PYTHON) -m media_quotes eval --gold-set synthetic-v2

# Fast local/full-suite run. Targeted runs stay fast; coverage is enforced by `make coverage`.
test:
	$(PYTHON) -m pytest

# Coverage gate runs the full suite. Integration tests use local services when the .env opts in
# and skip otherwise. The 85% floor lives in [tool.coverage.report].
coverage:
	$(PYTHON) -m pytest --cov=media_quotes --cov-report=term-missing

build:
	$(PYTHON) -m build

smoke:
	$(PYTHON) -m media_quotes --help >/dev/null
	$(PYTHON) -m media_quotes.cli --help >/dev/null
	@if command -v mq >/dev/null 2>&1; then mq --help >/dev/null; fi

requirements-check:
	$(PYTHON) scripts/ci/check_requirements.py

# docs/02-architecture.md: single gate; the CLI smoke exercises both module and installed entry points.
check: env-sync validate-data docs-qa format-check lint mypy basedpyright eval coverage build smoke requirements-check

# POSIX shell (Git Bash on Windows) is required for `clean`; `make check` needs no shell extras.
clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov build dist
	rm -rf src/media_quotes.egg-info
