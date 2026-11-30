# Real-source labeling packet — 2026-11-29

Status: **awaiting human labels**. This packet is a review input, not a gold set and not evidence of accuracy.

## Purpose

This packet closes RV-15 / Q-4. Reviewers must label real mandatory-source articles and quotes so the repository can measure article recall, quote and span recall, metadata accuracy, cleaning, section assignment, speaker attribution, and obsolescence on actual BBC and Reuters text. Code and models may prepare packets and calculate metrics; they must not supply labels.

## Frozen sample

| Field | Value |
| --- | --- |
| Sources | BBC and Reuters only |
| Window | 2026-10-01 through 2026-11-26 |
| Size | 12 articles per source: 6 from October and 6 from November |
| Selection | Deterministic `sha256("live-source-q4-v1:" + article_ref)` order within source and month |
| Splits | First 3 per month are calibration; last 3 per month are the final test split |
| Origin | Local live-feed blobs under `var/output/raw/<source>/`; no new network retrieval |
| Version | `live-source-q4-v1` |
| Reviewers | Manuel and Luis, independently |
| Adjudicator | Gameiro |
| Final split | Sealed after labels; no prompt, rule, threshold or extraction tuning on its results |

Do not tune prompts, rules, or thresholds on the final split. If a candidate blob is unreadable or duplicates another article, record it as unusable and select the next deterministic candidate before labeling begins.

## Reviewer instructions

Use two independent reviewers and one adjudicator. For each article, read the blob referenced by `article_ref`, not only the metadata title. Record:

- `relevant`: whether the Russia-Ukraine war is a major subject, not merely incidental.
- `quote spans`: exact quote text, canonical section ID, resolved speaker, and whether the quote is first-hand.
- `metadata`: the article's exact title, publication date, and byline as written on the page.
- `cleaning`: page furniture, ads, numbers, table symbols, or partial fragments that must not be accepted.
- `obsolete`: older quote ID, newer quote ID, and a one-sentence reason if a newer quote explicitly changes or replaces an older position.
- `adjudication`: disagreement, final verdict, reviewer names, and date.

Section IDs are `war_intensity`, `international_support`, `peace_initiatives`, `sanctions`, `resources`, and `other`. Metadata titles from Reuters sidecars may contain encoding artifacts; the article page is the source of truth.

Use this copy/paste shape for each `article_ref`:

```text
article_ref: blob://bbc/<sha>.html
relevance: relevant
quotes:
  - exact quote text | section_id | speaker | first-hand
metadata: exact title | YYYY-MM-DD | exact byline
cleaning: none
obsolete: none
```

If there are no relevant quotes, write `quotes: none`.

## BBC candidates

### October — calibration and final

| Split | Article ref | Published | Original URL | Sidecar title | Human relevance | Human quote labels | Human metadata | Cleaning notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| calibration | `blob://bbc/7f284cd980e66f8308113b0f805a9524a23f04b965f5ccf1b09bac60831500ca.html` | 2026-10-04 | https://www.bbc.co.uk/news/articles/cqy7l8gj21xno | _empty in sidecar_ | not relevant | | | |
| calibration | `blob://bbc/b5870557272ee219c8656123efab7c6a4fdbc537148b4f6a22396c71512429cd.html` | 2026-10-09 | https://www.bbc.co.uk/news/articles/cr624p1p1j83o | _empty in sidecar_ | not relevant | | | |
| calibration | `blob://bbc/8fd9995fdd2603866f214fad965517ca08322f51d12622452cd4d7e47a27fa70.html` | 2026-10-04 | https://www.bbc.co.uk/news/articles/cm9qzv4x1451o | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/7568301047412bb21cde6abac7d8f058e703f403d759a75941355966f6d7bb4e.html` | 2026-10-05 | https://www.bbc.co.uk/news/articles/cm9dwdd0z7d5o | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/b922ddefe7c057d4291b88b1af7ce88292c0aa5c3a9bcfd92b7a6b566296c322.html` | 2026-10-31 | https://www.bbc.co.uk/news/articles/cm5yn7d0qx1do | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/2ffdb934f35c88272fcf85220eb7c81ac1545177616ad44a8ac6346ba1c7f459.html` | 2026-10-20 | https://www.bbc.co.uk/news/articles/c58jzg2011w3o | _empty in sidecar_ | not relevant | | | |

### November — calibration and final

| Split | Article ref | Published | Original URL | Sidecar title | Human relevance | Human quote labels | Human metadata | Cleaning notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| calibration | `blob://bbc/070e52af8716c62e43bb138368d9d831212391d686a5098c9268aa43f04d4f9d.html` | 2026-11-07 | https://www.bbc.co.uk/news/articles/c3ewev11g1e0o | _empty in sidecar_ | not relevant | | | |
| calibration | `blob://bbc/2a1331ace0ce23abba9cd2538b94d41ce72a30d0c430291f80d836920dd88fe2.html` | 2026-11-17 | https://www.bbc.co.uk/news/articles/c34gnl1jzvldo | _empty in sidecar_ | not relevant | | | |
| calibration | `blob://bbc/53b64397b6dc6da21a2fdc6e5a5f393e3c65a731214d5295c8c7ea9f535243f2.html` | 2026-11-03 | https://www.bbc.co.uk/news/articles/c370pk1g752xo | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/deb47daff79da99c5d51e00fec156566a19d38522455b008695f7a3581b1bfe6.html` | 2026-11-12 | https://www.bbc.co.uk/news/articles/c6kg7274jgpmo | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/a4d1f2ce8e908d3a5d1762263b0b4543df9e21bd65ac06e7411cb061569758d5.html` | 2026-11-02 | https://www.bbc.co.uk/news/articles/ckd7qleg2lzwo | _empty in sidecar_ | not relevant | | | |
| final | `blob://bbc/cf230bdb823b2a29561cc6b9e99dd471d9d3706114c49183c1e47e3ae18ca647.html` | 2026-11-02 | https://www.bbc.co.uk/news/articles/ck3r5z2d8zrwo | _empty in sidecar_ | not relevant | | | |

## Reuters candidates

### October — calibration and final

| Split | Article ref | Published | Original URL | Sidecar title | Human relevance | Human quote labels | Human metadata | Cleaning notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| calibration | `blob://reuters/4e308305e9e15ffabbe62d4dcafc4e69e401d788d04406f8ff9bca879bfd53e1.html` | 2026-10-20 | https://www.reuters.com/world/rubio-says-ukraine-interceptors-may-not-have-been-delivered-not-political-2026-10-20/ | Rubio says Ukraine interceptors may not have been delivered, but not for political reasons | relevant | | | |
| calibration | `blob://reuters/b96fe3558474857516493ab0edb68fc6bcc2b028b8e3af7d26ef464fe9a6288e.html` | 2026-10-14 | https://www.reuters.com/business/media-telecom/what-is-starshield-spacexs-military-version-starlink-2026-10-23/ | What is going on with SpaceX's Starlink and Starshield in Ukraine? | relevant | | | |
| calibration | `blob://reuters/be865d2d6bfee77bef9682e5b0494a89902a519f390759b18ad8a0dc9b920757.html` | 2026-10-02 | https://www.reuters.com/world/asia-pacific/south-koreas-lee-threatens-action-against-ukraine-over-transfer-north-korean-2026-10-02/ | South Korea's Lee threatens action against Ukraine over transfer of North Koreans | relevant | | | |
| final | `blob://reuters/4a1c62e417dfb44b377d2d313d94c9b5cbca9db0991e0ac6f54047aafbe309c9.html` | 2026-10-01 | https://www.reuters.com/world/middle-east/us-sanctions-target-irans-auto-rail-sectors-after-blockade-chokes-shipping-lanes-2026-10-01/ | US sanctions target Iran's auto, rail sectors as blockade chokes ship lanes | relevant | | | |
| final | `blob://reuters/c97586dcaec46006d940c10dba34525b7086505a4ed0fed211d239a1d51adda7.html` | 2026-10-13 | https://www.reuters.com/business/energy/russia-hits-no-energy-targets-ukraine-first-time-since-trumps-truce-2026-10-13/ | Trump says US still sharing intel with Ukraine | relevant | | | |
| final | `blob://reuters/9e6282fc8fdf99c468bdf6afefdee69e8d99076a494d5f6d37d80129541a52cc.html` | 2026-10-03 | https://www.reuters.com/world/asia-pacific/north-koreas-kim-yo-jong-says-intermediate-range-missile-test-was-conducted-2026-10-03/ | North Korea's Kim Yo Jong says intermediate-range missile test was conducted | not relevant | | | |

### November — calibration and final

| Split | Article ref | Published | Original URL | Sidecar title | Human relevance | Human quote labels | Human metadata | Cleaning notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| calibration | `blob://reuters/8fe80d7561e77a20852105ebbd6850b0071bc650b947aeaa99f8647b29f1eb46.html` | 2026-11-19 | https://www.reuters.com/world/middle-east/houthi-missile-threat-towards-riyadh-causes-damage-saudi-led-coalition-says-2026-11-19/ | Riyadh's tallest skyscraper hit in Houthi strike on Saudi wealth fund HQ | not relevant | | | |
| calibration | `blob://reuters/d060f281ca7c6e3036e5da4114434f278e05d5507ea2e4e630da12d37e7aedbb.html` | 2026-11-13 | https://www.reuters.com/world/china/trump-hold-summit-with-xi-putin-shenzhen-thursday-ny-post-reports-2026-11-13/ | Trump to hold summit with Xi, Putin in Shenzhen on Thursday, NY Post reports | relevant | | | |
| calibration | `blob://reuters/8079d028c0489e4c6062c76fe4f0e29c4d6293ea0d1f662f47fcd1a0a9e67ab7.html` | 2026-11-16 | https://www.reuters.com/world/europe/kremlin-denies-estonian-accusation-russia-was-behind-attempted-arson-that-2026-11-16/ | Kremlin denies Estonian accusation Russia was behind attempted arson that prompted border closure | relevant | | | |
| final | `blob://reuters/9ac3dab35dbf230a92cf9a5b2ec44e3db1b91420d202b314bfc7dd4f2a976487.html` | 2026-11-20 | https://www.reuters.com/world/china/trump-says-he-putin-had-very-good-talks-ukraine-2026-11-20/ | Trump cites good talks with Putin on Ukraine, holds back on security guarantees | relevant | | | |
| final | `blob://reuters/5a1b08a24e3ecd7f7b9d4cd4532ab676a76727d48bb86fd7d160fb8f9addbec2.html` | 2026-11-05 | https://www.reuters.com/business/aerospace-defense/russia-may-have-rehearsed-attack-satellite-specialist-says-flagging-another-2026-11-05/ | Russia may have rehearsed attack on satellite, specialist says | relevant | | | |
| final | `blob://reuters/a0916800a11d7aa7b2af8f5ae55b393f0686c5f251f1eb86bb2dfde845d99a06.html` | 2026-11-10 | https://www.reuters.com/world/eus-von-der-leyen-pledges-50-million-speed-up-security-hub-black-sea-2026-11-10/ | EU's von der Leyen pledges €50 million to speed up security hub in the Black Sea | relevant | | | |

## Approval status

The sample, reviewers (Manuel and Luis), adjudicator (Gameiro), and sealed final split were approved by the user on 2026-11-29.

### Relevance labels — recorded 2026-11-29

Luis, Manuel and Gameiro independently agree on every relevance verdict in the tables above:

- **BBC:** all 12 articles are **not relevant**.
- **Reuters not relevant:** "Riyadh's tallest skyscraper hit in Houthi strike on Saudi wealth fund HQ" and "North Korea's Kim Yo Jong says intermediate-range missile test was conducted".
- **Reuters relevant:** all other 10 articles.

There is no disagreement to adjudicate. These are human labels and may be used as-is.

### Still pending

Quote spans, exact metadata, cleaning notes and obsolete pairs are **not yet labeled**. Machine-generated candidates exist only to speed human review; they are not labels and must not enter a gold set until a human approves them. See [the Reuters quote-label sheet](reuters-quote-label-sheet-2026-11-29.md). Do not fill labels from model output or from the repository's existing exports.
