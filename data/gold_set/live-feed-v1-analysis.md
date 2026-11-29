# `live-feed-v1` analysis

Generated on 2026-11-27 from `mq eval --gold-set live-feed-v1 --full`.
The JSON source of truth is the matching `eval-live-feed-v1.json` audit report.

## Outcome

**FAIL** — failed checks: `article_recall`, `full_requires_human_quote_labels`, `full_requires_obsolete_labels`, `language_accuracy`, `metadata_accuracy`, `obsolete_precision`, `quote_recall`, `section_accuracy`, `span_exact_match`.

This is an unapproved candidate. Its 21 quote labels are provisional, so the zero quote
metrics mean **not scored**, not that extraction found nothing. The Energy bills article is
now a non-relevant control; obsolete labels are still absent, so this cannot be production
evidence.

## Metrics

| Metric | Result | Threshold | Status |
| --- | ---: | ---: | --- |
| `article_recall` | 0.0000 | ≥ 0.90 | fail |
| `category_coverage` | not measured | — | — |
| `false_quote_rate` | not measured | — | — |
| `judge_kappa` | 1.0000 | ≥ 0.70 | pass |
| `language_accuracy` | 0.0000 | ≥ 0.80 | fail |
| `metadata_accuracy` | 0.0000 | ≥ 0.95 | fail |
| `obsolete_precision` | 0.0000 | ≥ 0.90 | fail |
| `quote_recall` | 0.0000 | ≥ 0.90 | fail |
| `section_accuracy` | 0.0000 | ≥ 0.90 | fail |
| `span_exact_match` | 0.0000 | ≥ 0.95 | fail |
| `topic_false_positive_rate` | 0.0000 | ≤ 0.00 | pass |
| `topic_precision` | 1.0000 | ≥ 0.90 | pass |
| `topic_recall` | 1.0000 | ≥ 0.75 | pass |
| `speaker_accuracy` | 0.0000 | informational | — |

Judge calibration: κ `1.0` on 9 articles; escalations 0; call failures 0; model `nvidia/nemotron-3.5-lightning:free`; prompt `judge-v1`.

## Dataset

| Item | Count |
| --- | ---: |
| Articles | 9 |
| Relevant | 8 |
| Non-relevant controls | 1 |
| Quote labels in file | 21 |
| Human-approved labels scored | 0 |
| Human-approved labels verified | 0 |
| Real negative candidates | 0 |
| Confirmed obsolete IDs | 0 |

Split: dev 2, test 1, train 6.

## Topic routing

| Expected / predicted | Accepted | Not accepted |
| --- | ---: | ---: |
| Relevant | 8 | 0 |
| Non-relevant | 0 | 1 |

Rule version(s): `1.3.1`.

| Source | Date | Expected | Decision | Score | Article |
| --- | --- | --- | --- | ---: | --- |
| bbc | 2026-11-22 | relevant | accepted | 4.9 | [Russian warship hit by Ukrainian drones in Libya, Zelensky says](https://www.bbc.co.uk/news/articles/cr894gjz0j0yo) |
| bbc | 2026-11-19 | relevant | accepted | 6.3 | [Trump, Putin and Xi release 'peace declaration' after historic meeting](https://www.bbc.co.uk/news/articles/c623j4ln97x7o) |
| bbc | 2026-11-26 | relevant | accepted | 3.5 | [UK reservists contacted as 'threat environment' rises, Streeting says](https://www.bbc.co.uk/news/articles/cvrlgznd9z4po) |
| bbc | 2026-11-18 | relevant | accepted | 6.6 | [Trump shakes hands with Putin and Xi ahead of historic talks in China](https://www.bbc.co.uk/news/articles/ck9d75x5wwwwo) |
| bbc | 2026-11-21 | relevant | accepted | 6.6 | [Russia-bound ship towed away after it was attacked in Gulf of Finland](https://www.bbc.co.uk/news/articles/cj752ddve27ko) |
| bbc | 2026-11-17 | relevant | accepted | 12.1 | [Putin's Crimean Bridge partly collapses as Zelensky hails 'unprecedented' attack by Ukraine](https://www.bbc.co.uk/news/articles/cw772jk4rvmxo) |
| bbc | 2026-11-25 | non-relevant | rejected | 2.8 | [Energy bills to rise by 26% from January after gas prices surge](https://www.bbc.co.uk/news/articles/cm20qnq33e90o) |
| bbc | 2026-11-18 | relevant | accepted | 8.0 | [Steve Rosenberg: Historic talks with Xi and Trump are a coup for Putin](https://www.bbc.co.uk/news/articles/c9n70gd320mpo) |
| bbc | 2026-11-21 | relevant | accepted | 9.8 | [Zelensky says Crimean Bridge strikes 'fair response' as he meets UK's Streeting](https://www.bbc.co.uk/news/articles/c6wy0qj7w5zqo) |

## Quote verification

No human-approved labels were scored; quote metrics are intentionally zero.

## Source coverage

| Source | Articles | Relevant | Controls | Quote labels |
| --- | ---: | ---: | ---: | ---: |
| bbc | 9 | 8 | 1 | 21 |

## Review and limitations

- Approve or replace provisional labels before using this set for quality claims.
- Add confirmed obsolete IDs before full governance use.
- Blob replay evaluates only cached local evidence; it does not grant collection rights.
- Results depend on local raw blobs and `.meta` sidecars under `var/output/raw/`; the gold
  JSON files alone are not portable evidence.
- Judge mode is shadow: calibration measures agreement but does not choose quotes.
