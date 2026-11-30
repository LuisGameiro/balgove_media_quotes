# Documentation

These are the developer docs for the Media Quotes Collection System: what it does, how it is built,
how to run each command concern, what is still open, and why the design is this way. The
[root README](../README.md) is the front door — start there for the project in two minutes and the
offline quick start. [`Test_News.md`](Test_News.md) is the original assignment, preserved verbatim
and never edited; [01 — Requirements](01-requirements.md) traces it to the implementation.

| Document | What it answers |
| --- | --- |
| [01 — Requirements](01-requirements.md) | Which brief requirement is met, and how far |
| [02 — Architecture](02-architecture.md) | Where data comes from, what is stored and what is written |
| [03 — Sources and rights](03-sources.md) | The registry, the T0 gate and route health |
| [04 — Repository structure](04-repository-structure.md) | Where files and generated artifacts belong |
| [05 — Command reference](05-command-reference.md) | Command index, shared flags and configuration |
| [05a — Basic run](05a-basic-run.md) | doctor, preflight, run, audit, eval and output paths |
| [05b — Collection](05b-collection.md) | fetch, sources, backfill and quote audit |
| [05c — Governance](05c-governance.md) | review, retention, restore, blob prune, purge-fixtures and graph |
| [05d — Operations](05d-operations.md) | bootstrap, Dagster, dashboard, topics, version and batch |
| [05e — Dagster guide](05e-dagster-guide.md) | From-zero Dagster walkthrough: commands, assets, checks, automation and backfill |
| [Manual validation](manual-validation.md) | Command-by-command runbook for offline, mutating, Dagster, graph and ops validation |
| [06 — What is left](06-whats-left.md) | Open work and completed milestones |
| [07 — Decision log](07-decision-log.md) | Why the design is this way |
| [08 — Capabilities and operations](08-capabilities-and-operations.md) | What the repo can do today: commands, scripts, sources, Postgres/Neon, Streamlit, Dagster, limits and current evidence |
| [09 — Review required](09-review-required.md) | Single register of operator approvals, evidence and recommendations |
| [09a — Obsolescence review](09a-obsolescence-review.md) | Evidence packet and recommended verdicts for all five live obsolescence flags |

## Interview tour

For a reviewer with limited time, this is the shortest path through the evidence:

1. [Root README](../README.md) — the problem, the design stance and the offline quick start.
2. [01 — Requirements](01-requirements.md) — requirement-by-requirement status, with the gaps named.
3. [02 — Architecture](02-architecture.md) — the pipeline, the deterministic/model boundary and the
   quality gate.
4. [07 — Decision log](07-decision-log.md) — why rights, provenance, canonical artifacts and
   opt-in automation are designed the way they are.
5. [06 — What is left](06-whats-left.md) — what is deliberately still open.
6. [08 — Capabilities and operations](08-capabilities-and-operations.md) — the full command surface,
   runbooks and audit backlog.
7. [09 — Review required](09-review-required.md) — every open operator decision in one register.
8. [09a — Obsolescence review](09a-obsolescence-review.md) — quote-level evidence for RV-10.

Follow a concern guide ([05a — Basic run](05a-basic-run.md) for the first data run) when you want to
trace a command through the code.

## Reading order

1. [Requirements](01-requirements.md) — scope and honest status.
2. [Architecture](02-architecture.md) — the main flow and boundaries.
3. [Sources](03-sources.md) — rights and live routes.
4. [Command index](05-command-reference.md) — then [Basic run](05a-basic-run.md) for the first data
   run.
5. [Collection](05b-collection.md), [Governance](05c-governance.md) and
   [Operations](05d-operations.md) as each concern becomes relevant.

Use [04](04-repository-structure.md) when looking for a file, [06](06-whats-left.md) when planning
work, and [07](07-decision-log.md) when a design choice is unclear.
