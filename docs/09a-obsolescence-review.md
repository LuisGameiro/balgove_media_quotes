# 09a — Obsolescence review packet

This packet supports RV-10. It reviews all five flags in the live review queue: three confirmed
labels and two proposals that were pending at review time. The operator rejected both pending
proposals on 2026-11-28; their queue verdicts are now recorded. No gold-set ID or acceptance threshold
was changed.

Obsolescence means a later event supersedes the earlier **status or position**. It does not mean the
older quote was false when spoken. Quotes from the same interview can supersede one another only
when the later statement explicitly changes or replaces the earlier position.

## Evidence integrity finding

The two reviewed flags used run-local quote IDs from the 2026-11-28 Tier-1 live runs. Those IDs and
their queue hashes are absent from the current Postgres rows and derived JSONL exports. The original
run logs and raw BBC blobs still preserve both quote pairs:

| Run | Raw blob | Pair preserved in the blob |
| --- | --- | --- |
| `dagster-2026-11-28-ukraine-war-live-t1-9a98bfe5` | `var/output/raw/bbc/29502a71becbbdc392ad75f56a52df02c037dcdba80f0382c542a74b1324cb7d.html` | `Q-20261126-0343` → `Q-20261126-2854` |
| `dagster-2026-11-28-ukraine-war-live-t1-8d14301a` | `var/output/raw/bbc/4ebe0b462fdbd5a94e1bbc9358cdb7dfae883bee84ae90f214f1fa21c3a748f4.html` | `Q-20261126-6050` → `Q-20261126-7237` |

Postgres reassigned display IDs when persisting the duplicate spans. The same article and quote text
currently appear under these canonical IDs:

| Run-local ID | Current canonical ID | Match basis |
| --- | --- | --- |
| `Q-20261126-0343` | `Q-20261126-4908` | Same BBC article URL and exact quote text |
| `Q-20261126-6050` | `Q-20261126-0621` | Same BBC article URL and exact quote text |
| `Q-20261126-2854`, `Q-20261126-7237` | `Q-20261126-1571` | Same BBC article URL and exact quote text |

Do not copy the run-local IDs into the held-out gold set. Reconcile them to canonical IDs first.

## Confirmed labels — retain

### Q-20261019-3748 — meeting uncertainty superseded by completed event

- Older quote, 2026-10-19: “There's been talks of a meeting. I don't know whether it's been finalized,
  but the president has been clear. He'd like the war in Ukraine and Russia to end.”
- Newer event, 2026-11-19: “The three leaders met for 90 minutes in China's south-eastern city of
  Shenzhen, on the sidelines of the Asia-Pacific Economic Cooperation (APEC) summit.”
- Assessment: the later summit resolves the earlier uncertainty about whether a meeting had been
  finalized. **Recommendation: retain `confirmed`.**

### Q-20261027-1390 — expanded ceasefire superseded by resumed fighting

- Older quote, 2026-10-27: “The ceasefire’s geographic area has expanded beyond Oleshky, within the
  Kherson Region, to provide safe passage for the humanitarian convoys.”
- Newer event, 2026-11-02: “Fighting has resumed in Ukraine's Kherson after a six-day truce brought
  quiet to the front-line region for the first time in years.”
- Assessment: resumed fighting supersedes the earlier current-status claim about the expanded
  ceasefire. **Recommendation: retain `confirmed`.**

### Q-20261031-3879 — ceasefire/evacuation status superseded by resumed fighting

- Older quote, 2026-10-31: “We have come a complicated way: from negotiations and agreeing on a
  ceasefire to delivering humanitarian aid directly to Oleshky and organising the evacuation of
  civilians,”
- Newer event, 2026-11-02: “Fighting has resumed in Ukraine's Kherson after a six-day truce brought
  quiet to the front-line region for the first time in years.”
- Assessment: the approved label treats the earlier ceasefire/evacuation situation as superseded
  event status, not as a false historical account. **Recommendation: retain `confirmed`.**

## Former pending proposals — rejected by operator

Both pending pairs come from the same BBC interview, published 2026-11-26, titled **“Zelensky tells
BBC US too focused on Middle East and not pushing Russia hard enough.”** The proposed newer quote is
the closing statement in both cases. Same-date pairing alone is not supersession.

### Q-20261126-0343 → Q-20261126-2854

- Older quote: “\[Russia\] wants us to run away, of course,”
- Proposed newer quote: “People can go, but we will try to defend our capital in any way. We need our
  capital. Without a capital, you don't have a country.”
- Context: consecutive statements about Russia's pressure, civilian movement and Kyiv's defence.
- Assessment: the statements are complementary. The later quote does not retract the earlier claim
  or replace its meaning. **Recommendation: `rejected` — not superseded.**

### Q-20261126-6050 → Q-20261126-7237

- Older quote: “Of course it's up to the President of the United States, but... it's strange,”
- Proposed newer quote: “People can go, but we will try to defend our capital in any way. We need our
  capital. Without a capital, you don't have a country.”
- Context: the older quote responds to Trump posting a photograph embracing Putin as “my friend”; the
  newer quote is the interview's closing statement about defending Kyiv.
- Assessment: unrelated subjects within one article. **Recommendation: `rejected` — not superseded.**

## Operator verdicts recorded

| ID | Recommended verdict | Operator verdict |
| --- | --- | --- |
| `Q-20261126-0343` | Reject | Rejected by Balgove Innovations on 2026-11-28 |
| `Q-20261126-6050` | Reject | Rejected by Balgove Innovations on 2026-11-28 |

The live queue now records both rejections with reason code `not-superseded`. Before RV-10 expands
`obsolete_quote_ids`, reconcile any future candidates to canonical IDs and obtain human labels; do
not invent labels or lower the 0.90 obsolete-precision threshold.

## Expansion review procedure

1. Freeze the three approved IDs and the current gold-set version.
2. Reconcile each candidate by canonical ID, article URL, exact quote text and span. Put unmatched,
   duplicate and ambiguous cases in a separate exception list; do not guess.
3. Build a review packet with the older and newer quotes, publication dates, article links, surrounding
   context and an empty verdict field.
4. Have two reviewers label independently. A later quote must explicitly change or replace the earlier
   status or position; same date, same interview or related subject is not enough.
5. Adjudicate disagreements and record reviewer, date, verdict and reason. Only then add the approved
   IDs to a new held-out gold-set version.
6. Re-run the full evaluation and keep every existing threshold, including obsolete precision ≥0.90.
