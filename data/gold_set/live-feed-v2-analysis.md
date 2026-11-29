# `live-feed-v2` analysis

Generated on 2026-11-27 from `mq eval --gold-set live-feed-v2 --full`.
The JSON source of truth is the matching `eval-live-feed-v2.json` audit report.

## Outcome

**PASS** — failed checks: none.

## Metrics

| Metric | Result | Threshold | Status |
| --- | ---: | ---: | --- |
| `article_recall` | 1.0000 | ≥ 0.90 | pass |
| `category_coverage` | 1.0000 | ≥ 0.80 | pass |
| `false_quote_rate` | 0.0000 | ≤ 0.00 | pass |
| `judge_kappa` | 1.0000 | ≥ 0.70 | pass |
| `language_accuracy` | 1.0000 | ≥ 0.80 | pass |
| `metadata_accuracy` | 1.0000 | ≥ 0.95 | pass |
| `obsolete_precision` | 1.0000 | ≥ 0.90 | pass |
| `quote_recall` | 1.0000 | ≥ 0.90 | pass |
| `section_accuracy` | 0.9524 | ≥ 0.90 | pass |
| `span_exact_match` | 1.0000 | ≥ 0.95 | pass |
| `topic_false_positive_rate` | 0.0000 | ≤ 0.00 | pass |
| `topic_precision` | 1.0000 | ≥ 0.90 | pass |
| `topic_recall` | 1.0000 | ≥ 0.75 | pass |
| `speaker_accuracy` | 0.9048 | informational | — |

Judge calibration: κ `1.0` on 12 articles; escalations 0; call failures 0; model `nvidia/nemotron-3.5-lightning:free`; prompt `judge-v1`.

## Dataset

| Item | Count |
| --- | ---: |
| Articles | 12 |
| Relevant | 8 |
| Non-relevant controls | 4 |
| Quote labels in file | 21 |
| Human-approved labels scored | 21 |
| Human-approved labels verified | 21 |
| Real negative candidates | 3 |
| Confirmed obsolete IDs | 3 |

Split: dev 1, test 1, train 10.

## Topic routing

| Expected / predicted | Accepted | Not accepted |
| --- | ---: | ---: |
| Relevant | 8 | 0 |
| Non-relevant | 0 | 4 |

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
| bbc | 2026-11-18 | non-relevant | rejected | 2.8 | [Guernsey States to debate 0.5% social security contributions cut](https://www.bbc.co.uk/news/articles/cqgm39mwjgjpo) |
| bbc | 2026-11-15 | non-relevant | rejected | 2.8 | [Judo champion Teddy Riner shakes up French presidential race with surprise candidacy](https://www.bbc.co.uk/news/articles/c6dj1e8wyykmo) |
| bbc | 2026-11-16 | non-relevant | rejected | 2.8 | [Miliband: I won't resign if government approves Rosebank oil field](https://www.bbc.co.uk/news/articles/crvg2n8vwyqdo) |

## Quote verification

21 of 21 human-approved labels verified. Article recall is 1.0; quote recall is 1.0; section accuracy is 0.9524; speaker accuracy is 0.9048 (informational).

### Verification and attribution differences

| Source | Quote | Issue | Expected speaker | Extracted speaker |
| --- | --- | --- | --- | --- |
| bbc | if, God forbid, this country did find itself at war | speaker mismatch | Wes Streeting | The Telegraph |
| bbc | damage to critical infrastructure systems | speaker mismatch | Vitali Klitschko | Volodymyr Zelenskyy |
| bbc | The more Putin tries to divide us, the more resolute we become, | section mismatch other -> war_intensity | Wes Streeting | Wes Streeting |

## Source coverage

| Source | Articles | Relevant | Controls | Quote labels |
| --- | ---: | ---: | ---: | ---: |
| bbc | 12 | 8 | 4 | 21 |

## Review and limitations

- All acceptance checks pass on the approved 12-article set.
- Speaker accuracy remains informational and below 1.0; the differences above preserve
  the approved human labels rather than rewriting them to match extraction.
- This small BBC-only set does not establish all-source completeness.
- Results depend on local raw blobs and `.meta` sidecars under `var/output/raw/`; the gold
  JSON files alone are not portable evidence.
- Judge mode is shadow: calibration measures agreement but does not choose quotes.
