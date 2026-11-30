# Real-source evaluation — 2026-11-29

Status: **awaiting human labels**. This document is the reporting template for RV-15 / Q-4. Do not fill metric values from code output until the labeling packet in [real-source labeling](real-source-labeling-packet-2026-11-29.md) has been approved and converted into `data/gold_set/live-source-q4-v1.json`.

## Inputs to freeze

| Field | Value |
| --- | --- |
| Gold set | `live-source-q4-v1` |
| Provenance | `live_feed` |
| Sources | BBC, Reuters |
| Window | 2026-10-01 through 2026-11-26 |
| Split used for final metrics | `test`, sealed after label approval |
| Calibration split | `train` and `dev`; reviewers may refine instructions here only |
| Reviewers | Manuel and Luis, independently |
| Adjudicator | Gameiro |
| Judge mode for deterministic run | `off` |
| Judge mode for paid run | `AI_JUDGE_MODE=advisory` or `decision`, only after separate budget approval |

## Commands

```bash
AI_JUDGE_MODE=off uv run python -m media_quotes eval --gold-set live-source-q4-v1 --date 2026-11-26 --split test
uv run python -m media_quotes eval --gold-set live-source-q4-v1 --date 2026-11-26 --split test --full
```

Store the raw reports under `var/output/audit/` and copy only the summary values below.

## Deterministic metrics — test split

| Metric | Target | Result | Pass | Notes |
| --- | --- | --- | --- | --- |
| Article recall | ≥ 0.90 | _pending_ | _pending_ | Per-source values required |
| Quote recall | ≥ 0.90 | _pending_ | _pending_ | Count human-approved spans only |
| Exact span match | 1.00 | _pending_ | _pending_ | Fail closed on drift |
| Metadata accuracy | ≥ 0.95 | _pending_ | _pending_ | Exact title, date and byline where labelled |
| Section accuracy | ≥ 0.90 | _pending_ | _pending_ | Per-source values required |
| False-quote / cleaning rate | 0.00 | _pending_ | _pending_ | Include page furniture negatives |
| Speaker accuracy | informational | _pending_ | n/a | Report but do not gate |
| Topic recall / precision / false-positive rate | ≥ 0.75 / ≥ 0.90 / 0.00 | _pending_ | _pending_ | Include non-relevant controls |
| Obsolete precision | ≥ 0.90 | _pending_ | _pending_ | Human-adjudicated obsolete pairs only |

## Paid judge metrics

| Metric | Target | Result | Notes |
| --- | --- | --- | --- |
| Judge kappa | ≥ 0.70 | _pending_ | Record model snapshot |
| Escalations | report count | _pending_ | Escalations are not silent agreements |
| Judge call failures | 0 expected | _pending_ | Record exception type only |
| Judge model snapshot | pinned | _pending_ | No alias such as `latest` |

## Per-source breakdown

| Source | Articles evaluated | Relevant found / expected | Quotes verified / expected | Metadata exact | Section exact | Cleaning failures | Open gaps |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BBC | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |
| Reuters | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

## Acceptance

The real-source requirement is closed only when the final test split passes the thresholds, per-source results are reported, every unresolved gap is named, and reviewers sign the report with date and name. A passing synthetic evaluation does not close this item.
