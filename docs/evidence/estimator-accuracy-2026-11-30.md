# Estimator accuracy evidence (2026-11-30)

Metric implemented in `src/media_quotes/risk_controls/budget.py`:

```
error = (actual_paid_calls - estimated_billed_calls) / estimated_billed_calls
target = abs(error) <= 0.20
```

`estimate_error(0, 0)` is exact; `estimate_error(0, >0)` is unbounded.

Evidence in `var/output/audit/backfill-audit-2026-10-01-2026-11-26.md`
(window 2026-10-04, source `bbc`, estimate `16 billed calls`):

| Run | Actual paid calls | Error | Within ±20% |
| --- | --- | --- | --- |
| 1 | 2 | -87.5% | no |
| 2 | 1 | -93.75% | no |
| 3 | 0 | -100% | no |

Status: **open**. The flat estimator without cache calibration does not meet the target.

Calibration is implemented in `src/media_quotes/cli/ops.py::_observed_cache_rate`: for
`source_mode=live` and `provenance=live_feed`, the estimate uses the prior identical run's
paid-call rate from its manifest. The existing manifests predate that field, so there is no
post-calibration estimate/actual pair to measure yet. Closing the target requires one fresh
dry-run estimate followed by an executed live backfill whose manifest records `paid_calls`,
then applying `estimate_error` to that pair. No new run was performed for this evidence note.
