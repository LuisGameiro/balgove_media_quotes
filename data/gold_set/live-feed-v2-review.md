# `live-feed-v2-review` review packet

This packet preserves the pre-approval candidate and review decisions for 12 real BBC blobs. The
approved result is `live-feed-v2.json`; this document remains the audit trail for what changed.

This packet records the review that produced approved `live-feed-v2.json`: the three Energy bills
quotes were rejected, that article is a non-relevant control, the other 21 quote labels were
approved, and all three obsolescence proposals were confirmed.

## Articles to review

| Date | Proposed relevance | Article | Blob |
| --- | --- | --- | --- |
| 2026-11-22 | Relevant | [Russian warship hit by Ukrainian drones in Libya, Zelensky says](https://www.bbc.co.uk/news/articles/cr894gjz0j0yo) | `70bf7e6bdf9e1f31bdab82ac75a937885159e09bd8efff8bee6c62839a8fd294` |
| 2026-11-19 | Relevant | [Trump, Putin and Xi release 'peace declaration' after historic meeting](https://www.bbc.co.uk/news/articles/c623j4ln97x7o) | `3062ab12fbb3a63a430c38bdc334dbf1ba6755b23398f9eef61a96da5da5e0d4` |
| 2026-11-26 | Relevant | [UK reservists contacted as 'threat environment' rises, Streeting says](https://www.bbc.co.uk/news/articles/cvrlgznd9z4po) | `e3b2377c8f7e7c7ff3bcea183962e3a88e9345b80bd029159b01379732f210c7` |
| 2026-11-18 | Relevant | [Trump shakes hands with Putin and Xi ahead of historic talks in China](https://www.bbc.co.uk/news/articles/ck9d75x5wwwwo) | `7a2924d623d146e31bb4fcfe2f7f4f701039a69962ddd60b2267014b7a109509` |
| 2026-11-21 | Relevant | [Russia-bound ship towed away after it was attacked in Gulf of Finland](https://www.bbc.co.uk/news/articles/cj752ddve27ko) | `eeded33aa0fbbdbb341807e70f5a053eeba8e7ed4407fa36fb99501d7d87b8f5` |
| 2026-11-17 | Relevant | [Putin's Crimean Bridge partly collapses as Zelensky hails 'unprecedented' attack by Ukraine](https://www.bbc.co.uk/news/articles/cw772jk4rvmxo) | `264e22a186991b25dcd144340b3eab59f31ff6e0e1210f5b26497bace95fc65c` |
| 2026-11-25 | Relevant | [Energy bills to rise by 26% from January after gas prices surge](https://www.bbc.co.uk/news/articles/cm20qnq33e90o) | `f12424403e2b933ae049ea6256ee54618ad77c6abddfd2ef7854c688adb2da4f` |
| 2026-11-18 | Relevant | [Steve Rosenberg: Historic talks with Xi and Trump are a coup for Putin](https://www.bbc.co.uk/news/articles/c9n70gd320mpo) | `8b94593647bed3e988272fdcfd0722eb4e0b889300aeecd34660f825dfb6b219` |
| 2026-11-21 | Relevant | [Zelensky says Crimean Bridge strikes 'fair response' as he meets UK's Streeting](https://www.bbc.co.uk/news/articles/c6wy0qj7w5zqo) | `53f4533fa6cbff7f091e743f9a04fce8bd865b1d8f7cf66e12c9ca4c2f61d8a2` |
| 2026-11-18 | Proposed non-relevant | [Guernsey States to debate 0.5% social security contributions cut](https://www.bbc.co.uk/news/articles/cqgm39mwjgjpo) | `3e11537a2648eb8fce7f8eb0d1bfcc0a0cd9e621fd106e2a50c5f5f63bfa8fa1` |
| 2026-11-15 | Proposed non-relevant | [Judo champion Teddy Riner shakes up French presidential race with surprise candidacy](https://www.bbc.co.uk/news/articles/c6dj1e8wyykmo) | `cf6fee798478cba06155e21e2527f95a90e3f21afc7dc067183889b19078915b` |
| 2026-11-16 | Proposed non-relevant | [Miliband: I won't resign if government approves Rosebank oil field](https://www.bbc.co.uk/news/articles/crvg2n8vwyqdo) | `8ec1be58a34e7f1eaac14ca227694dae2ab0621f40cbbfb6a4e5ce69811dd101` |

Raw files are under `var/output/raw/bbc/<digest>.html`; fetch-time URL and provenance are in the
matching `.meta` file.

## Quote labels to review

For every row, compare the proposed span with the raw blob, then mark **Approve**, **Correct** or
**Reject**. Apply approved changes to `data/gold_set/live-feed-v2-review.json`; set
`human_label: true` only for approved spans.

### Russian warship hit by Ukrainian drones in Libya, Zelensky says

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “escalation of tensions in the region” | Kremlin | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “expansion of terrorist activity in the Baltic” | Dmitry Peskov | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “We paid attention to Zelensky's statements about it” | Dmitry Peskov | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |

### Trump, Putin and Xi release 'peace declaration' after historic meeting

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “positive interaction among major powers is not a matter of choice, but a mandatory requirement” | Xi Jinping | `peace_initiatives` | [ ] Approve [ ] Correct [ ] Reject |
| “Vladimir Putin and Xi Jinping are not our friends” | John Curtis | `peace_initiatives` | [ ] Approve [ ] Correct [ ] Reject |
| “I don't think anyone even expected everything to go so well.” | Vladimir Putin | `peace_initiatives` | [ ] Approve [ ] Correct [ ] Reject |

### UK reservists contacted as 'threat environment' rises, Streeting says

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “if, God forbid, this country did find itself at war” | Wes Streeting | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “You can't not look at what's going on in Europe and not be concerned about a threat environment which has deteriorated in recent years and is sadly increasing,” | Wes Streeting | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |

### Trump shakes hands with Putin and Xi ahead of historic talks in China

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “move forward steadily and boldly” | Xi Jinping | `other` | [ ] Approve [ ] Correct [ ] Reject |
| “stable as a mountain, unshaken by storms” | Xi Jinping | `other` | [ ] Approve [ ] Correct [ ] Reject |

### Russia-bound ship towed away after it was attacked in Gulf of Finland

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “temporary aviation and maritime restrictions” | Finnish border officials | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “War is spilling over into our immediate vicinity,” | Petteri Orpo | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “Ukraine has the right to fight back against the aggressor.” | Petteri Orpo | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |

### Putin's Crimean Bridge partly collapses as Zelensky hails 'unprecedented' attack by Ukraine

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “damage to critical infrastructure systems” | Vitali Klitschko | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “deal a very heavy blow to the morale of the Russians” | Andrii | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |
| “be restored following Ukrainian strikes, and it will be even better than before” | Dmitry Peskov | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |

### Energy bills to rise by 26% from January after gas prices surge

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “reminding them of their responsibilities” | Neil Kenward | `other` | [ ] Approve [ ] Correct [ ] Reject |
| “We are staring down the barrel of a brutal winter,” | Clare Moriarty | `other` | [ ] Approve [ ] Correct [ ] Reject |
| “For too long, British families have been paying the price for conflicts overseas and volatile fossil fuel markets,” | Miatta Fahnbulleh | `resources` | [ ] Approve [ ] Correct [ ] Reject |

### Steve Rosenberg: Historic talks with Xi and Trump are a coup for Putin

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “We really don't want this to turn into 'Yalta 2, 3, 4' with a redistribution of influence,” | Volodymyr Zelenskyy | `peace_initiatives` | [ ] Approve [ ] Correct [ ] Reject |
| “We see such examples in the failed attempts to isolate our country, Russia, which has faced unprecedented sanctions pressure,” | Vladimir Putin | `sanctions` | [ ] Approve [ ] Correct [ ] Reject |

### Zelensky says Crimean Bridge strikes 'fair response' as he meets UK's Streeting

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| “maximalist demands are not realistic” | Friedrich Merz | `peace_initiatives` | [ ] Approve [ ] Correct [ ] Reject |
| “The more Putin tries to divide us, the more resolute we become,” | Wes Streeting | `other` | [ ] Approve [ ] Correct [ ] Reject |
| “detected a drone strike on a Russian merchant vessel” | Finnish Defence Ministry | `war_intensity` | [ ] Approve [ ] Correct [ ] Reject |

## Corrections already proposed

- Replaced weak or fragmentary labels with complete verbatim spans where possible.
- Corrected clear attribution errors, including Streeting quotes previously attributed to “Today”
  or “The Telegraph”, the infrastructure-damage quote previously attributed to Zelensky instead of
  Klitschko, and the Ofgem quote previously attributed to Citizens Advice.
- Normalised speaker proposals to person names where the article identifies them.
- Assigned proposed sections across `war_intensity`, `peace_initiatives`, `sanctions`, `resources`
  and `other`.
- Added three proposed non-relevant real articles and three real BBC footer/navigation/image-credit
  negatives.

These corrections are still provisional. Approve or edit each quote in
`data/gold_set/live-feed-v2-review.json`; set `human_label: true` only after review.

## What “obsolete” means

An obsolete quote is an older quote that should no longer be presented as the **current** situation
because newer, first-hand, rights-cleared evidence supersedes it. It is not the same as an off-topic
quote, a wrong speaker label, or simply an old publication date. A historically true statement can
still be marked obsolete for current-digest use when circumstances have changed.

Each proposal must identify:

- the exact old quote ID and content hash;
- the exact newer article snapshot and content hash;
- whether the newer evidence is first-hand and rights-cleared;
- the superseding text and a rationale;
- a decision ID, confidence and review state;
- the reviewer, review time and reason code after a decision.

A quote is hidden only when the flag is `confirmed`, the evidence is first-hand and rights-cleared,
a reviewer and review time exist, and the 24-hour provisional hold has expired. Evaluation targets
at least **0.90 obsolete precision** against held-out human labels; two consecutive evaluations below
that threshold trip the drift guard.

## Proposed obsolete quotes

Three proposals were added to `var/output/audit/review-queue-live_feed.json` and all three are now
**confirmed** by the reviewer. Their old IDs are listed in the candidate gold set's
`obsolete_quote_ids`.

### Decision 1 — `Q-20261019-3748`

**Old quote — Marco Rubio, 2026-10-19:**

> There's been talks of a meeting. I don't know whether it's been finalized, but the president has been clear. He'd like the war in Ukraine and Russia to end.

Source: [Rubio says Ukraine and Russia should be focused on ending the war](https://www.reuters.com/world/china/rubio-says-ukraine-russia-should-be-focused-ending-war-2026-10-19/)

**Newer article evidence — BBC, 2026-11-19:**

> The three leaders met for 90 minutes in China's south-eastern city of Shenzhen, on the sidelines of the Asia-Pacific Economic Cooperation (APEC) summit.

Source: [Trump, Putin and Xi release 'peace declaration' after historic meeting](https://www.bbc.co.uk/news/articles/c623j4ln97x7o)

**Question:** Did the 19 November summit make the old uncertainty about whether a meeting was finalized obsolete?

[x] Confirm obsolete  
[ ] Keep current / reject proposal

### Decision 2 — `Q-20261027-1390`

**Old quote — Melania Trump, 2026-10-27:**

> The ceasefire’s geographic area has expanded beyond Oleshky, within the Kherson Region, to provide safe passage for the humanitarian convoys.

Source: [First lady Melania Trump says Ukraine-Russia ceasefire expanded within Kherson](https://www.reuters.com/world/europe/first-lady-melania-trump-says-ukraine-russia-ceasefire-expanded-within-kherson-2026-10-27/)

**Newer article evidence — BBC, 2026-11-02:**

> Fighting has resumed in Ukraine's Kherson after a six-day truce brought quiet to the front-line region for the first time in years.

Source: [Fighting returns to Kherson region after longest Ukraine war ceasefire](https://www.bbc.co.uk/news/articles/ckg5jlyp66jzo)

**Question:** Did the return of fighting make the old expanded-ceasefire status obsolete?

[x] Confirm obsolete  
[ ] Keep current / reject proposal

### Decision 3 — `Q-20261031-3879`

**Old quote — Dmytro Lubinets, 2026-10-31:**

> We have come a complicated way: from negotiations and agreeing on a ceasefire to delivering humanitarian aid directly to Oleshky and organising the evacuation of civilians,

Source: [Starved residents of Russian-occupied Oleshky return to Ukraine during a rare local ceasefire](https://www.reuters.com/world/europe/three-planes-carrying-residents-evacuated-oleshky-arrive-belarus-news-agency-2026-10-31/)

**Newer article evidence — BBC, 2026-11-02:**

> Fighting has resumed in Ukraine's Kherson after a six-day truce brought quiet to the front-line region for the first time in years.

Source: [Fighting returns to Kherson region after longest Ukraine war ceasefire](https://www.bbc.co.uk/news/articles/ckg5jlyp66jzo)

**Question:** Did the return of fighting make the old evacuation/ceasefire status obsolete?

[x] Confirm obsolete  
[ ] Keep current / reject proposal

All three proposals are now recorded as `confirmed`. The pending live review list should be empty:

```powershell
uv run python -m media_quotes review --action list --provenance live_feed
```

The confirmed old IDs are already copied into the candidate gold set's `obsolete_quote_ids`.

## Approval and publication

1. Review all 12 articles, 24 quote spans, speakers, sections and three negatives.
2. Set approved quote labels to `human_label: true`.
3. The three obsolescence proposals are confirmed and their IDs are already in
   `obsolete_quote_ids`.
4. Publish an approved copy as `live-feed-v2.json` with an updated `version` and `notice`.
5. Point Dagster's `GoldSetEvalConfig` and `GoldSetCheckConfig` defaults at `live-feed-v2`.
6. Run `mq eval --gold-set live-feed-v2 --full` and the Dagster governance job.

Full evaluation may still fail `judge_kappa`: live gold sets do not invent judge agreement, and
human/model calibration remains separate work.
