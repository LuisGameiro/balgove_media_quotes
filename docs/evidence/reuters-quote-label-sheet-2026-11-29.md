# Reuters quote-label sheet — 2026-11-29

Status: **awaiting human quote approval**. This sheet is a review input, not a gold set and not accuracy evidence.

## Purpose

Relevance is already labeled and recorded in [the labeling packet](real-source-labeling-packet-2026-11-29.md). This sheet closes the remaining label gap for the **10 relevant Reuters articles**: exact quote text, section ID, resolved speaker, first-hand flag, exact title/date/byline, cleaning notes and obsolete pairs.

Candidates come from `var/output/audit/reuters-quote-candidates-2026-11-29.json`, produced by running the repository's own `parse_newspaper_html` over the frozen blobs. **Machine output is not a human label.** Every candidate below is marked `REQUIRED — not approved`; it becomes a gold-set label only after Manuel and Luis agree, Gameiro adjudicates any disagreement, and the user confirms.

Section IDs are `war_intensity`, `international_support`, `peace_initiatives`, `sanctions`, `resources`, `other`. The blob is the source of truth for metadata; sidecar titles may contain encoding artifacts.

For each candidate, a human must keep or correct the quote text, set `section_id`, resolve the speaker, set first-hand (`yes`/`no`), and record exact title | YYYY-MM-DD | byline, cleaning notes and obsolete pairs. Where no machine quote span exists, the human must confirm `quotes: none` or supply exact quote text from the blob.

---

## Calibration — October

### Rubio says Ukraine interceptors may not have been delivered, but not for political reasons

- article_ref: `blob://reuters/4e308305e9e15ffabbe62d4dcafc4e69e401d788d04406f8ff9bca879bfd53e1.html`
- url: https://www.reuters.com/world/rubio-says-ukraine-interceptors-may-not-have-been-delivered-not-political-2026-10-20/
- published (sidecar): 2026-10-20
- extracted title: Rubio says Ukraine interceptors may not have been delivered, but not for political reasons
- extracted byline: Reuters
- extracted date: 2026-10-20
- machine quote spans: 2

| # | Quote text | Section | Speaker | Speaker surface | Attribution | First-hand | Human approval |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | I think the important takeaway is that there has not been some deliberate political directive to go out and harm Ukraine, | other | _unlabeled_ | _unlabeled_ | _none_ | _unlabeled_ | **REQUIRED — not approved** |
| 2 | There's nothing being deliberately denied to Ukraine, | war_intensity | State Marco Rubio | Rubio | Rubio said | _unlabeled_ | **REQUIRED — not approved** |

Offsets into the extracted body: #1 chars 389–510; #2 chars 717–770.

### What is going on with SpaceX's Starlink and Starshield in Ukraine?

- article_ref: `blob://reuters/b96fe3558474857516493ab0edb68fc6bcc2b028b8e3af7d26ef464fe9a6288e.html`
- url: https://www.reuters.com/business/media-telecom/what-is-starshield-spacexs-military-version-starlink-2026-10-23/
- published (sidecar): 2026-10-14
- extracted title: What is going on with SpaceX's Starlink and Starshield in Ukraine?
- extracted byline: Reuters
- extracted date: 2026-10-14
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

### South Korea's Lee threatens action against Ukraine over transfer of North Koreans

- article_ref: `blob://reuters/be865d2d6bfee77bef9682e5b0494a89902a519f390759b18ad8a0dc9b920757.html`
- url: https://www.reuters.com/world/asia-pacific/south-koreas-lee-threatens-action-against-ukraine-over-transfer-north-korean-2026-10-02/
- published (sidecar): 2026-10-02
- extracted title: South Korea's Lee threatens action against Ukraine over transfer of North Koreans
- extracted byline: Kyu-Seok Shim
- extracted date: 2026-10-02
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

## Final — October

### US sanctions target Iran's auto, rail sectors as blockade chokes ship lanes

- article_ref: `blob://reuters/4a1c62e417dfb44b377d2d313d94c9b5cbca9db0991e0ac6f54047aafbe309c9.html`
- url: https://www.reuters.com/world/middle-east/us-sanctions-target-irans-auto-rail-sectors-after-blockade-chokes-shipping-lanes-2026-10-01/
- published (sidecar): 2026-10-01
- extracted title: US sanctions target Iran's auto, rail sectors as blockade chokes ship lanes
- extracted byline: Timothy Gardner
- extracted date: 2026-10-01
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

### Trump says US still sharing intel, even as Ukraine reports attacks with no warnings

- article_ref: `blob://reuters/c97586dcaec46006d940c10dba34525b7086505a4ed0fed211d239a1d51adda7.html`
- url: https://www.reuters.com/business/energy/russia-hits-no-energy-targets-ukraine-first-time-since-trumps-truce-2026-10-13/
- published (sidecar): 2026-10-13 (sidecar title: "Trump says US still sharing intel with Ukraine")
- extracted title: Trump says US still sharing intel, even as Ukraine reports attacks with no warnings
- extracted byline: Olena Harmash, Daniel Flynn
- extracted date: 2026-10-13
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

## Calibration — November

### Trump to hold summit with Xi, Putin in Shenzhen on Thursday, NY Post reports

- article_ref: `blob://reuters/d060f281ca7c6e3036e5da4114434f278e05d5507ea2e4e630da12d37e7aedbb.html`
- url: https://www.reuters.com/world/china/trump-hold-summit-with-xi-putin-shenzhen-thursday-ny-post-reports-2026-11-13/
- published (sidecar): 2026-11-13
- extracted title: Trump to hold summit with Xi, Putin in Shenzhen on Thursday, NY Post reports
- extracted byline: Reuters
- extracted date: 2026-11-13
- machine quote spans: 1

| # | Quote text | Section | Speaker | Speaker surface | Attribution | First-hand | Human approval |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | We'll talk a lot of things, including denuclearization, but we'll be talking a lot of things, | peace_initiatives | Donald Trump | Trump | Trump told | _unlabeled_ | **REQUIRED — not approved** |

Offsets into the extracted body: #1 chars 3578–3671.

### Kremlin denies Estonian accusation Russia was behind attempted arson that prompted border closure

- article_ref: `blob://reuters/8079d028c0489e4c6062c76fe4f0e29c4d6293ea0d1f662f47fcd1a0a9e67ab7.html`
- url: https://www.reuters.com/world/europe/kremlin-denies-estonian-accusation-russia-was-behind-attempted-arson-that-2026-11-16/
- published (sidecar): 2026-11-16
- extracted title: Kremlin denies Estonian accusation Russia was behind attempted arson that prompted border closure
- extracted byline: Reuters
- extracted date: 2026-11-16
- machine quote spans: 1

| # | Quote text | Section | Speaker | Speaker surface | Attribution | First-hand | Human approval |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | They are entirely baseless. We therefore cannot accept such accusations. We do not accept them, we do not condone them, we disagree with them, and we completely reject these accusations, | other | Dmitry Peskov | Peskov | said Peskov | _unlabeled_ | **REQUIRED — not approved** |

Offsets into the extracted body: #1 chars 936–1122.

## Final — November

### Trump cites good talks with Putin on Ukraine, holds back on security guarantees

- article_ref: `blob://reuters/9ac3dab35dbf230a92cf9a5b2ec44e3db1b91420d202b314bfc7dd4f2a976487.html`
- url: https://www.reuters.com/world/china/trump-says-he-putin-had-very-good-talks-ukraine-2026-11-20/
- published (sidecar): 2026-11-20
- extracted title: Trump cites good talks with Putin on Ukraine, holds back on security guarantees
- extracted byline: Bo Erickson, Doina Chiacu
- extracted date: 2026-11-20
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

### Russia may have rehearsed attack on satellite, specialist says, flagging another approach

- article_ref: `blob://reuters/5a1b08a24e3ecd7f7b9d4cd4532ab676a76727d48bb86fd7d160fb8f9addbec2.html`
- url: https://www.reuters.com/business/aerospace-defense/russia-may-have-rehearsed-attack-satellite-specialist-says-flagging-another-2026-11-05/
- published (sidecar): 2026-11-05 (sidecar title: "Russia may have rehearsed attack on satellite, specialist says")
- extracted title: Russia may have rehearsed attack on satellite, specialist says, flagging another approach
- extracted byline: Cassell Bryan-Low, Joey Roulette
- extracted date: 2026-11-05
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

### EU's von der Leyen pledges €50 million to speed up security hub in the Black Sea

- article_ref: `blob://reuters/a0916800a11d7aa7b2af8f5ae55b393f0686c5f251f1eb86bb2dfde845d99a06.html`
- url: https://www.reuters.com/world/eus-von-der-leyen-pledges-50-million-speed-up-security-hub-black-sea-2026-11-10/
- published (sidecar): 2026-11-10
- extracted title: EU's von der Leyen pledges €50 million to speed up security hub in the Black Sea
- extracted byline: Reuters
- extracted date: 2026-11-10
- machine quote spans: **0** — human must confirm `quotes: none` or supply exact quote text from the blob.

---

## Approval record (fill after review)

Use this shape for each of the 10 articles. Nothing here is approved yet.

```text
article_ref: blob://reuters/<sha>.html
quotes:
  - exact quote text | section_id | speaker | first-hand | APPROVED by <name> on YYYY-MM-DD
  # or: quotes: none (confirmed by <name> on YYYY-MM-DD)
metadata: exact title | YYYY-MM-DD | exact byline
cleaning: none | <page furniture, ads, numbers or fragments to reject>
obsolete: none | <older quote id> -> <newer quote id>: <one-sentence reason>
reviewers: Manuel, Luis
adjudicator: Gameiro
date: YYYY-MM-DD
```

Only after this record is complete may a gold set be created and the sealed final split evaluated.
