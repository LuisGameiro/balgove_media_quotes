# Gold sets

These files are evaluation data, not collected reporting. They measure extraction, relevance and
section assignment against known labels.

| File | Contents | Used by |
| --- | --- | --- |
| `synthetic-v1.json` | 70 labelled synthetic articles split 60/20/20 across the six war sections | Deterministic regression checks; `mq eval --gold-set synthetic-v1` |
| `synthetic-v2.json` | 176 labelled synthetic fixtures spanning all sources and sections | Topic matrix generation and the all-sources matrix test |
| `live-feed-v1.json` | Initial candidate: 9 real BBC blobs and 24 provisional quotes | Superseded by `live-feed-v2.json` |
| `live-feed-v2-review.json` | Review candidate: 12 real BBC blobs and 24 provisional quotes | Approval history; see `live-feed-v2-review.md` |
| `live-feed-v2.json` | Approved: 12 real BBC blobs, 21 human-approved quotes, 4 non-relevant controls, 3 real negatives and 3 confirmed obsolete IDs | Superseded by `live-feed-v3.json` |
| `live-feed-v3-candidate.json` | Review candidate: 32 real articles across ten sources, 28 provisional new quotes and 2 new off-topic controls | Approval history; see `live-feed-v3-review.md` |
| `live-feed-v3.json` | Approved: 32 real articles across ten sources, 46 human-approved quotes, 7 non-relevant controls, 3 real negatives and 3 confirmed obsolete IDs | Dagster's default full evaluation |

Every `article_ref` points to a local fixture or content-addressed blob. Validation checks those
references when evaluation runs. Live blob refs require the corresponding files and `.meta`
sidecars under `var/output/raw/<source_id>/`; they are not synthetic fixtures.

`live-feed-v3.json` is the approved live gold set. It contains 46 human-approved quote labels and
seven non-relevant controls. Two incomplete labels were rejected, and the North Korea article was
excluded as non-relevant. The three obsolete IDs are confirmed in the live review queue. Full
evaluation can still fail on measured quality thresholds, which is intentional.

Synthetic sets cannot establish obsolete-precision or real-source completeness targets. Those need
held-out human labels from real reporting; see [`../../docs/06-whats-left.md`](../../docs/06-whats-left.md).
