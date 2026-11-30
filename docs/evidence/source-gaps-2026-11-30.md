# Enabled-source gap evidence (2026-11-30)

Baseline: `var/output/audit/dagster-2026-11-28-ukraine-war-live.json`.

| Source | Result | Gap detail |
| --- | --- | --- |
| Kyiv Independent | 9 quotes, 1 gap | `no_coverage`, score 2.1, only "kyiv" matched |
| The Hindu | 11 quotes, 3 gaps | `no_coverage`, scores 0.7–2.8 |
| Indian Express | 0 discovered, 0 quotes, 1 gap | `no_coverage`, no terms |

Live feed checks on 2026-11-30 (read-only):

- Kyiv Independent `news-archive/rss/` and The Hindu `news/international/feeder/default.rss`
  are current and contain multiple Ukraine articles. Their canary gaps are topic-gate
  rejections of weakly relevant articles under the approved rule `1.3.1`. The global rule was
  **not** changed; lowering its thresholds would invalidate the approved gold-set evidence.
- Indian Express's general `feed/` is current but fast-rotating; its official
  `section/world/feed/` retained dated Ukraine entries. Parsing that feed for 2026-11-27 with
  `require_ukraine_topic=True` returned 3 relevant entries, including two Zelenskyy/Putin
  articles.

Change made: `data/sources/indianexpress.json` now prefers the official world-section RSS
(priority 80) and keeps the general feed as fallback (priority 90). Generated CSVs were
regenerated with `mq sources --action sync-csv`. Rights, `enabled`, and `approved` flags are
unchanged.

Not done: no live canary or Dagster run was executed after the route change, and no global
topic-rule change was made. The remaining Kyiv/Hindu gaps are not proven route failures; they
need a fresh canary and a deliberate decision to count off-topic feed items differently before
any further code change.
