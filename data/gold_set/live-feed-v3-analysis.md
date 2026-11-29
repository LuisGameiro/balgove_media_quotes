# `live-feed-v3` analysis

Generated on 2026-11-27 from `mq eval --gold-set live-feed-v3 --full`.
The JSON source of truth is the matching `eval-live-feed-v3.json` audit report.

## Outcome

**PASS** — failed checks: none.

Topic routing and quote verification pass every approved label. The DW Peter Magyar quote
raises article recall to `23/25=0.92`, above the unchanged `0.90` threshold.

## Metrics

| Metric | Result | Threshold | Status |
| --- | ---: | ---: | --- |
| `article_recall` | 0.9200 | ≥ 0.90 | pass |
| `category_coverage` | 1.0000 | ≥ 0.80 | pass |
| `false_quote_rate` | 0.0000 | ≤ 0.00 | pass |
| `judge_kappa` | 0.7962 | ≥ 0.70 | pass |
| `language_accuracy` | 1.0000 | ≥ 0.80 | pass |
| `metadata_accuracy` | 1.0000 | ≥ 0.95 | pass |
| `obsolete_precision` | 1.0000 | ≥ 0.90 | pass |
| `quote_recall` | 1.0000 | ≥ 0.90 | pass |
| `section_accuracy` | 0.9787 | ≥ 0.90 | pass |
| `span_exact_match` | 1.0000 | ≥ 0.95 | pass |
| `topic_false_positive_rate` | 0.0000 | ≤ 0.00 | pass |
| `topic_precision` | 1.0000 | ≥ 0.90 | pass |
| `topic_recall` | 1.0000 | ≥ 0.75 | pass |
| `speaker_accuracy` | 0.9149 | informational | — |

Judge calibration: κ `0.7962` on 32 articles; escalations 0; call failures 0; model `nvidia/nemotron-3.5-lightning:free`; prompt `judge-v1`.

## Dataset

| Item | Count |
| --- | ---: |
| Articles | 32 |
| Relevant | 25 |
| Non-relevant controls | 7 |
| Quote labels in file | 47 |
| Human-approved labels scored | 47 |
| Human-approved labels verified | 47 |
| Real negative candidates | 3 |
| Confirmed obsolete IDs | 3 |

Split: dev 6, test 6, train 20.

## Topic routing

| Expected / predicted | Accepted | Not accepted |
| --- | ---: | ---: |
| Relevant | 25 | 0 |
| Non-relevant | 0 | 7 |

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
| anadolu | 2026-11-26 | relevant | accepted | 8.2 | [US envoy says largest prisoner swap of Russia-Ukraine war to take place 'very soon, before the holidays'](https://www.aa.com.tr/en/russia-ukraine-war/us-envoy-says-largest-prisoner-swap-of-russia-ukraine-war-to-take-place-very-soon-before-the-holidays/4138130) |
| dw | 2026-11-25 | relevant | accepted | 9.5 | [Magyar meets Zelenskyy: Hungary and Ukraine make a fresh start after the icy relations of the Orban era](https://www.dw.com/en/peter-magyar-meets-volodymyr-zelenskyy-hungary-and-ukraine-make-a-fresh-start-after-the-icy-relations-of-the-viktor-orban-era/a-80054175?maca=en-rss-en-all-1573-rdf) |
| dw | 2026-11-25 | non-relevant | rejected | 4.8 | [North Korea expels Swiss envoy over sanctions on camp accused of indoctrinating Ukrainian children](https://www.dw.com/en/north-korea-expels-swiss-envoy-over-sanctions-on-camp-accused-of-indoctrinating-ukrainian-children/a-80043648?maca=en-rss-en-all-1573-rdf) |
| guardian | 2026-11-26 | relevant | accepted | 12.2 | [Ukraine war briefing: Stop using tear gas on battlefield, dozens of countries tell Russia](https://www.theguardian.com/world/2026/nov/26/ukraine-war-briefing-stop-using-tear-gas-on-battlefield-dozens-of-countries-tell-russia) |
| guardian | 2026-11-25 | relevant | accepted | 10.2 | [Ukraine war briefing: Zelenskyy and Hungary PM hail new era of cooperation after Orbán](https://www.theguardian.com/world/2026/nov/25/ukraine-war-briefing-zelenskyy-and-hungary-pm-hail-new-era-of-cooperation-after-orban) |
| guardian | 2026-11-25 | relevant | accepted | 8.7 | [‘Russia wants more than Ukraine,’ Germany’s Merz warns – as it happened](https://www.theguardian.com/world/live/2026/nov/25/ukraine-russia-energy-strikes-mark-rutte-donald-trump-friedrich-merz-germany-latest-news-updates) |
| interfaxukraine | 2026-11-25 | relevant | accepted | 6.5 | [Koretsky and EBRD Vice President discuss Ukraine’s financial needs, cooperation priorities for 2027](https://en.interfax.com.ua/news/general/1242471.html) |
| interfaxukraine | 2026-11-25 | relevant | accepted | 3.1 | [PABSEC calls on parliaments of Organization's member states to condemn Russia's policy of deporting Ukrainian children](https://en.interfax.com.ua/news/general/1242467.html) |
| kyivindependent | 2026-11-26 | relevant | accepted | 3.5 | [US billionaire, government agency ink deal to acquire sanctioned Russian oil giant Lukoil's global assets](https://kyivindependent.com/us-consortium-announces-deal-to-acquire-sanctioned-russian-oil-company-lukoils-global-subsidiary/) |
| kyivindependent | 2026-11-26 | relevant | accepted | 7.7 | [Ukrainian drones attack key Russian fertilizer plant linked to explosives production, Stavropol Krai governor says](https://kyivindependent.com/ukrainian-drones-attack-key-russian-fertilizer-plant-linked-to-explosives-production-in-stavropol-krai-local-official-says/) |
| kyivindependent | 2026-11-25 | relevant | accepted | 4.9 | [No good news from US on accelerating air defense missile deliveries, Zelensky says](https://kyivindependent.com/no-good-news-from-us-on-accelerating-air-defense-missile-deliveries-zelensky-says/) |
| lemonde | 2026-11-25 | relevant | accepted | 8.7 | [How Ukraine is disrupting Russia's Africa operations by hitting arms shipments in the Mediterranean](https://www.lemonde.fr/en/le-monde-africa/article/2026/11/25/how-ukraine-is-disrupting-russia-s-africa-operations-by-hitting-arms-shipments-in-the-mediterranean_6788476_124.html) |
| reuters | 2026-11-27 | relevant | accepted | 10.7 | [IAEA working with Russia, Ukraine on ceasefire to repair power link at Zaporizhzhia nuclear plant](https://www.reuters.com/business/energy/iaea-working-with-russia-ukraine-ceasefire-repair-power-link-zaporizhzhia-2026-11-27/) |
| reuters | 2026-11-26 | relevant | accepted | 7.0 | [Trump says he asked Putin to 'pull back' military aggression throughout Europe](https://www.reuters.com/world/europe/trump-says-hed-like-see-putin-pull-back-military-aggression-europe-2026-11-26/) |
| reuters | 2026-11-26 | relevant | accepted | 7.9 | [Zelenskiy says Russia preparing new mass strike in coming days](https://www.reuters.com/world/zelenskiy-says-russia-preparing-new-mass-strike-coming-days-2026-11-26/) |
| reuters | 2026-11-18 | relevant | accepted | 4.2 | [Trump, Xi and Putin release 'peace declaration' from unprecedented summit](https://www.reuters.com/world/china/trumps-historic-meeting-with-xi-putin-headlines-asia-trip-2026-11-18/) |
| suspilne | 2026-11-26 | relevant | accepted | 11.9 | [Путін хоче не лише миру, а й спробувати змінити відносини зі США — Кушнер](https://suspilne.media/1457592-putin-hoce-ne-lise-miru-a-j-sprobuvati-zminiti-vidnosini-zi-ssa-kusner/) |
| tass | 2026-11-26 | relevant | accepted | 7.5 | [Europe should choose single representative for Ukraine talks — US envoy](https://tass.com/world/2224977) |
| reuters | 2026-11-26 | non-relevant | rejected | 5.5 | [Kazakhstan boosts AI cooperation with Russia, which is hungry for advanced US chips](https://www.reuters.com/business/finance/kazakhstan-boosts-ai-cooperation-with-russia-which-is-hungry-advanced-us-chips-2026-11-26/) |
| reuters | 2026-11-17 | non-relevant | rejected | 4.2 | [Wildlife whereabouts lost as Russian researchers cut off from satellite tracking](https://www.reuters.com/business/environment/wildlife-whereabouts-lost-russian-researchers-cut-off-satellite-tracking-2026-11-17/) |

## Quote verification

47 of 47 human-approved labels verified. Article recall is 0.92; quote recall is 1.0; section accuracy is 0.9787; speaker accuracy is 0.9149 (informational).

### Relevant articles without approved quote labels

| Source | Article |
| --- | --- |
| lemonde | [How Ukraine is disrupting Russia's Africa operations by hitting arms shipments in the Mediterranean](https://www.lemonde.fr/en/le-monde-africa/article/2026/11/25/how-ukraine-is-disrupting-russia-s-africa-operations-by-hitting-arms-shipments-in-the-mediterranean_6788476_124.html) |
| suspilne | [Путін хоче не лише миру, а й спробувати змінити відносини зі США — Кушнер](https://suspilne.media/1457592-putin-hoce-ne-lise-miru-a-j-sprobuvati-zminiti-vidnosini-zi-ssa-kusner/) |

### Verification and attribution differences

| Source | Quote | Issue | Expected speaker | Extracted speaker |
| --- | --- | --- | --- | --- |
| bbc | if, God forbid, this country did find itself at war | speaker mismatch | Wes Streeting | The Telegraph |
| bbc | damage to critical infrastructure systems | speaker mismatch | Vitali Klitschko | Volodymyr Zelenskyy |
| bbc | The more Putin tries to divide us, the more resolute we become, | section mismatch other -> war_intensity | Wes Streeting | Wes Streeting |

## Source coverage

| Source | Articles | Relevant | Controls | Quote labels |
| --- | ---: | ---: | ---: | ---: |
| anadolu | 1 | 1 | 0 | 2 |
| bbc | 12 | 8 | 4 | 21 |
| dw | 2 | 1 | 1 | 1 |
| guardian | 3 | 3 | 0 | 6 |
| interfaxukraine | 2 | 2 | 0 | 4 |
| kyivindependent | 3 | 3 | 0 | 4 |
| lemonde | 1 | 1 | 0 | 0 |
| reuters | 6 | 4 | 2 | 7 |
| suspilne | 1 | 1 | 0 | 0 |
| tass | 1 | 1 | 0 | 2 |

## Review and limitations

- **Rule review:** `ukraine-war-v1` 1.3.1 keeps the broad soft exclusions from 1.3.0.
  An exclusion in the title or URL now rejects the article; a body-only mention remains
  `uncertain`. No additional topic phrases or hard exclusions were added. Review the breadth
  of `talks` and `ai` before wider use.
- **Label review:** the approved DW Peter Magyar quote raises article recall to `0.92` and
  governance now passes. The Le Monde and Suspilne articles remain relevant without approved
  quote labels; approving one in either would raise article recall further, but is not required
  for the current threshold. No other label or threshold was changed.
- Both Anadolu labels now verify with speaker `Jared Kushner`, including attribution across
  a relative clause and a trailing `he said`. The approved labels were not changed.
- Blob replay uses an in-memory enabled adapter row only. Disabled sources remain
  disabled for production collection, and no translation or retrieval rights changed.
- Results depend on local raw blobs and `.meta` sidecars under `var/output/raw/`; the gold
  JSON files alone are not portable evidence.
- Judge mode is shadow: calibration measures agreement but does not choose quotes.
