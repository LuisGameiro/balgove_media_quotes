# Operator evidence — 2026-11-29

This file is the tracked, secret-free summary behind the operator decisions in
[09 — Review required](../09-review-required.md). Raw runtime files remain under ignored
`var/output/`; this summary is the portable review record.

## 57-day backfill

- Scope: BBC and Reuters, 2026-10-01 through 2026-11-26, `ukraine-war`, live archive mode.
- Canonical manifests: 57 unique days, 1,200 quotes, 429 disclosed gaps, zero fatal discovery issues.
- Raw audit: `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`.
- A later same-scope rerun replaced the 2026-10-24 and 2026-11-15 derived exports. Postgres retained
  the original 30 and 25 records; recovered copies are under
  `var/output/audit/backfill-recovered-quotes-2026-11-29/`.
- Fresh scratch reruns under topic rule 1.3.1 produced 1 and 8 quotes. The original runs used rule
  1.1.0; current results are not a like-for-like completeness comparison.
- Reuters remained blocked by HTTP 401/404. Chrome does not bypass those access controls.

## Staging checks

- Caddy internal HTTPS returned 200 for the dashboard root and health endpoint.
- Load test: 10 readers for 60 seconds per phase, zero errors, HTTPS p95 125 ms, Postgres read p95
  406 ms, no increase in idle transactions.
- Raw evidence: `var/output/audit/production-readiness-2026-11-28.json`.

## Restore rehearsal

- Postgres 16 scratch dump/restore, bootstrap, doctor, database-backed restore drill and reverify
  passed on 2026-11-28.
- Result: 7 records repaired and 1 expected quarantine.
- The quarterly runner is implemented; production service-account registration belongs to the
  production host owner.

## Operator decisions

- Reuters licence is sufficient; the public route remains blocked.
- AP and Guardian Open Platform API collection are blocked until rights and access are supplied.
- Public dashboard reachability is not required; local Caddy HTTPS is accepted.

## Quality gate

- `scripts/ci/check.ps1` completed with `AI_JUDGE_MODE=off`: **2,001 tests passed, 90.58%
  coverage**, with env sync, data validation, docs QA, Ruff, mypy, basedpyright, both synthetic
  evaluations, package build, CLI smoke and requirements freshness passing.
- Local Postgres 16 and Neo4j integration tests passed.
- Docker image `media-quotes:principal-fixes` built successfully. Runtime smoke testing is blocked
  by the local Docker environment: both the project image and unmodified `python:3.12-slim` fail
  with `input/output error`, while Alpine runs normally.
- The principal-review fixes and second repository pass are complete in the working tree. Nothing
  has been committed or pushed.
