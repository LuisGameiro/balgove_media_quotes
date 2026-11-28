# `live-feed-v3` review and approval record

This review produced approved `live-feed-v3.json`: 32 real articles across ten sources, 47 human-approved quote labels and seven non-relevant controls. Two incomplete labels were rejected, and the North Korea article was excluded as non-relevant. The final deterministic split is 20 train / 6 dev / 6 test. A DW Peter Magyar quote was approved on 2026-11-27 to bring article recall above the unchanged threshold.

The final labels are in `data/gold_set/live-feed-v3.json`. This packet records the review decisions.

## New articles

| Source | Date | Proposed relevance | Article | Blob |
| --- | --- | --- | --- | --- |
| anadolu | 2026-11-26 | Relevant | [US envoy says largest prisoner swap of Russia-Ukraine war to take place 'very soon, before the holidays](https://www.aa.com.tr) | `f678f0342f84bedcb2f8e3d5cea062b060839a12f1b0fe9a7efb2f4f785d1ab5` |
| dw | 2026-11-25 | Relevant | [Magyar meets Zelenskyy: Hungary and Ukraine make a fresh start after the icy relations of the Orban era](https://www.dw.com/en/peter-magyar-meets-volodymyr-zelenskyy-hungary-and-ukraine-make-a-fresh-start-after-the-icy-relations-of-the-viktor-orban-era/a-80054175) | `6715c7976b3e0bbab9d3eda5e0e5de9c72c6545d838b9e8dce95eea4f1a3be9b` |
| dw | 2026-11-25 | Excluded / non-relevant | [North Korea expels Swiss envoy over sanctions on camp accused of indoctrinating Ukrainian children](https://www.dw.com/en/north-korea-expels-swiss-envoy-over-sanctions-on-camp-accused-of-indoctrinating-ukrainian-children/a-80043648) | `eca2fa72fad35d3d29bb5a70d2fb3fdb6daba957380d1446186f53014889f14e` |
| guardian | 2026-11-26 | Relevant | [Ukraine war briefing: Stop using tear gas on battlefield, dozens of countries tell Russia](https://www.theguardian.com/world/2026/nov/26/ukraine-war-briefing-stop-using-tear-gas-on-battlefield-dozens-of-countries-tell-russia) | `9bd1f7ce8274108f257b9f9295c2ae2020d0fd5047788f3ae6f27cdd9cc8e360` |
| guardian | 2026-11-25 | Relevant | [Ukraine war briefing: Zelenskyy and Hungary PM hail new era of cooperation after Orbán](https://www.theguardian.com/world/2026/nov/25/ukraine-war-briefing-zelenskyy-and-hungary-pm-hail-new-era-of-cooperation-after-orban) | `a2d9340d12326a253599099766aa4e0873717cc2f8460b6be20f5b945f7049ae` |
| guardian | 2026-11-25 | Relevant | [‘Russia wants more than Ukraine,’ Germany’s Merz warns – as it happened](https://www.theguardian.com/world/live/2026/nov/25/ukraine-russia-energy-strikes-mark-rutte-donald-trump-friedrich-merz-germany-latest-news-updates) | `0d6d16a84f667da8e98fbee658c5bf562d7a21e587806f96e735328d29a269a4` |
| interfaxukraine | 2026-11-25 | Relevant | [Koretsky and EBRD Vice President discuss Ukraine’s financial needs, cooperation priorities for 2027](https://en.interfax.com.ua/news/general/1242471.html) | `a66c658dbda63ff52dfe403465f0aa7c07d3cf61f9d26ec852531997179f6b28` |
| interfaxukraine | 2026-11-25 | Relevant | [PABSEC calls on parliaments of Organization's member states to condemn Russia's policy of deporting Ukrainian children](https://en.interfax.com.ua/news/general/1242467.html) | `794f776687b5568d924313e3521abb8dacd2cef2e7934b6e8014910da1bd96a7` |
| kyivindependent | 2026-11-26 | Relevant | [US billionaire, government agency ink deal to acquire sanctioned Russian oil giant Lukoil's global assets](https://kyivindependent.com/us-consortium-announces-deal-to-acquire-sanctioned-russian-oil-company-lukoils-global-subsidiary/) | `0f152da857a9aca338a0682b4d263d034fa525c0c1f2810200e21a5256f96142` |
| kyivindependent | 2026-11-26 | Relevant | [Ukrainian drones attack key Russian fertilizer plant linked to explosives production, Stavropol Krai governor says](https://kyivindependent.com/ukrainian-drones-attack-key-russian-fertilizer-plant-linked-to-explosives-production-in-stavropol-krai-local-official-says/) | `c189390e671da044d039c3681e5d88d084e5cfde77367b99b2311e647485f043` |
| kyivindependent | 2026-11-25 | Relevant | [No good news from US on accelerating air defense missile deliveries, Zelensky says](https://kyivindependent.com/no-good-news-from-us-on-accelerating-air-defense-missile-deliveries-zelensky-says/) | `afff23b352275e75d0176d345d1a53227732bee28af58fb519b30daffc53439d` |
| lemonde | 2026-11-25 | Relevant | [How Ukraine is disrupting Russia's Africa operations by hitting arms shipments in the Mediterranean](https://www.lemonde.fr/en/le-monde-africa/article/2026/11/25/how-ukraine-is-disrupting-russia-s-africa-operations-by-hitting-arms-shipments-in-the-mediterranean_6788476_124.html) | `c0cbe61915bd9646d4bd906cf8ddf9db7e30ae75598faf24100e4ed0c05df150` |
| reuters | 2026-11-27 | Relevant | [IAEA working with Russia, Ukraine on ceasefire to repair power link at Zaporizhzhia nuclear plant](https://www.reuters.com/business/energy/iaea-working-with-russia-ukraine-ceasefire-repair-power-link-zaporizhzhia-2026-11-27/) | `5e97ca7aeda9d8a6c01fc890d1b23c92e81d90b8b875f8e367f2f1d8c33e2971` |
| reuters | 2026-11-26 | Relevant | [Trump says he asked Putin to 'pull back' military aggression throughout Europe](https://www.reuters.com/world/europe/trump-says-hed-like-see-putin-pull-back-military-aggression-europe-2026-11-26/) | `0157a3736b079a9c9186c4f5d2cc67710d58bef6e8894931c874a662dcebe75c` |
| reuters | 2026-11-26 | Relevant | [Zelenskiy says Russia preparing new mass strike in coming days](https://www.reuters.com/world/zelenskiy-says-russia-preparing-new-mass-strike-coming-days-2026-11-26/) | `9d4068326e2f6a805960aaf0294fb9ae271ba46e77f4c675337641bdf89cdd78` |
| reuters | 2026-11-18 | Relevant | [Trump, Xi and Putin release 'peace declaration' from unprecedented summit](https://www.reuters.com/world/china/trumps-historic-meeting-with-xi-putin-headlines-asia-trip-2026-11-18/) | `143d59b9012db5594ca3228d126b53f80190a66b3eec64b2ae358c88b83a445b` |
| suspilne | 2026-11-26 | Relevant | [Путін хоче не лише миру, а й спробувати змінити відносини зі США — Кушнер](https://suspilne.media/1457592-putin-hoce-ne-lise-miru-a-j-sprobuvati-zminiti-vidnosini-zi-ssa-kusner/) | `6cceead99d57228c1fa160b0731fec477bbeebce3ca35d5bcac8249f67b413e4` |
| tass | 2026-11-26 | Relevant | [Europe should choose single representative for Ukraine talks — US envoy](https://tass.com/world/2224977) | `f182081c688223123cea694d89dd79d72f807bbfc1eabaadfdff07160c93e97f` |
| reuters | 2026-11-26 | Proposed non-relevant | [Kazakhstan boosts AI cooperation with Russia, which is hungry for advanced US chips](https://www.reuters.com/business/finance/kazakhstan-boosts-ai-cooperation-with-russia-which-is-hungry-advanced-us-chips-2026-11-26/) | `5f0f6a7eee14b4455a23f7778011160f2ef6645f55e42e3585e26117cfcd7a0b` |
| reuters | 2026-11-17 | Proposed non-relevant | [Wildlife whereabouts lost as Russian researchers cut off from satellite tracking](https://www.reuters.com/business/environment/wildlife-whereabouts-lost-russian-researchers-cut-off-satellite-tracking-2026-11-17/) | `a0d1c2de3a391d9182453fab5bdac7e9b71a3f701fe9577bc78121498d505441` |

## Provisional quote labels

### US envoy says largest prisoner swap of Russia-Ukraine war to take place 'very soon, before the holidays'

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| We are not going to decide anything without agreement with Europe and without agreement of Ukraine, | Jared Kushner | `international_support` | [x] Approve |
| goal of the trilateral (talks earlier this month in Abu Dhabi involving the US, Russia and Ukraine) was really to number one see if we could accomplish a big humanitarian prisoner exchange. | Jared Kushner | `peace_initiatives` | [x] Approve |

### Magyar meets Zelenskyy: Hungary and Ukraine make a fresh start after the icy relations of the Orban era

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| it will be important to see | Berlin | `other` | [x] Reject |

### North Korea expels Swiss envoy over sanctions on camp accused of indoctrinating Ukrainian children

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| Any act of violating the sovereign rights of the DPRK and the interests of its citizens can never be welcomed by us, | Pyongyang | `sanctions` | [x] Exclude article |

### Ukraine war briefing: Stop using tear gas on battlefield, dozens of countries tell Russia

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| Russia is escalating in the Baltic region, in Poland, on the Black Sea; Russia is escalating in space, and Russia is by now also escalating massively here in our own country. | Friedrich Merz | `international_support` | [x] Approve |
| It cannot be said often enough, against the far right as much as the far left: Russia knows exactly what it wants. And Russia wants more than Ukraine, | Friedrich Merz | `international_support` | [x] Approve |

### Ukraine war briefing: Zelenskyy and Hungary PM hail new era of cooperation after Orbán

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| We see that the Kyiv regime continues to attack our refining facilities, despite the US president’s appeal and direct request to refrain from such attacks. But the Kyiv authorities are ignoring this advice, | Vladimir Putin | `war_intensity` | [x] Approve |
| Zelenskyy and I could simply go and fly to Moscow. The two of us. As a guarantor of his safety, I could sit with him and fly to Moscow, | Alexander Lukashenko | `war_intensity` | [x] Approve |

### ‘Russia wants more than Ukraine,’ Germany’s Merz warns – as it happened

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| According to preliminary information, three Russian MiG-31s and two Su-34s have been struck and will be unable to fly for some time. The extent of the damage and the exact number of affected aircraft are currently being verified. There is a possibility of even better news, | Sergiy Koretskyi | `war_intensity` | [x] Approve |
| Everything inside is scorched, completely destroyed. You can still see the windows, but they’re gutted. The entire structure of the house next to mine had to be torn down, too. And they’ve given the owner nothing so far. | Esteban | `other` | [x] Approve |

### Koretsky and EBRD Vice President discuss Ukraine’s financial needs, cooperation priorities for 2027

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| We are interested in new joint projects, including the procurement of locomotives for Ukrzaliznytsia, the development of road corridors connecting to the EU, and the construction of a standard-gauge (European-gauge) railway line in Lviv region. We also talked about accelerating the preparation of new investment projects, | Serhiy Koretsky | `war_intensity` | [x] Approve |
| I asked the EBRD to strengthen its role in establishing a war-risk insurance mechanism. | Serhiy Koretsky | `international_support` | [x] Approve |

### PABSEC calls on parliaments of Organization's member states to condemn Russia's policy of deporting Ukrainian children

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| The resolution calls on the parliaments of PABSEC member states… to condemn, at the appropriate level, the Russian Federation's policies regarding the militarization, ideological indoctrination, deportation, and forced displacement of Ukrainian children, | Deputy Chairperson Olena Kondratiuk | `other` | [x] Approve |
| On the return of Ukrainian children and their protection from illegal deportation, forced displacement, ideological indoctrination, and militarization, | Deputy Chairperson Olena Kondratiuk | `other` | [x] Approve |

### US billionaire, government agency ink deal to acquire sanctioned Russian oil giant Lukoil's global assets

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| restricted custodial account for five years or until sanctions are lifted, | Eldridge Industries | `sanctions` | [x] Approve |

### Ukrainian drones attack key Russian fertilizer plant linked to explosives production, Stavropol Krai governor says

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| the industrial zone of Nevinnomyssk | Vladimorov | `war_intensity` | [x] Approve |

### No good news from US on accelerating air defense missile deliveries, Zelensky says

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| We are working out the component-related issues and other technical matters. The process of integrating the components has already begun, | Volodymyr Zelenskyy | `war_intensity` | [x] Approve |
| Unfortunately, we don't have any good news from the United States yet on accelerating deliveries. Deliveries are still delayed, | Volodymyr Zelenskyy | `war_intensity` | [x] Approve |

### IAEA working with Russia, Ukraine on ceasefire to repair power link at Zaporizhzhia nuclear plant

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| together with the plant’s location on the front line of an active war zone, results in an extremely precarious offsite power connection | Director General Rafael Grossi | `war_intensity` | [x] Approve |
| after protection devices switched on | Director General Rafael Grossi | `war_intensity` | [x] Reject |

### Trump says he asked Putin to 'pull back' military aggression throughout Europe

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| I really believe this is a strong possibility — Thousands of people are being killed each and every month, A COMPLETE BLOODBATH, | Donald Trump | `war_intensity` | [x] Approve |
| The biggest problem to that settlement is the fact that you have two leaders that really hate each other, | Donald Trump | `war_intensity` | [x] Approve |

### Zelenskiy says Russia preparing new mass strike in coming days

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| In the coming days, please pay attention to the alarms of missile threats. And in Russia, they should know that we will rebuild what is ours and retaliate against every Russian strike. | Volodymyr Zelenskyy | `war_intensity` | [x] Approve |
| Unfortunately, we have information about a new mass strike being prepared by the Russians, | Volodymyr Zelenskyy | `war_intensity` | [x] Approve |

### Trump, Xi and Putin release 'peace declaration' from unprecedented summit

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| it's nice to have people that have 4,000 nuclear weapons as a friend as opposed to an enemy. | Asia Trump | `peace_initiatives` | [x] Approve |
| numerous shared interests in the settlement of regional conflicts, including obviously the conflict in Ukraine. | Putin Putin | `peace_initiatives` | [x] Approve |

### Europe should choose single representative for Ukraine talks — US envoy

| Proposed quote | Proposed speaker | Proposed section | Decision |
| --- | --- | --- | --- |
| If we could have one representative, that would be ideal. But I think the group of eight actually works, | Jared Kushner | `peace_initiatives` | [x] Approve |
| That's not for me to decide, | Jared Kushner | `peace_initiatives` | [x] Approve |

## Approval recorded

- All remaining provisional labels were approved and set to `human_label: true`.
- “it will be important to see” was rejected.
- “after protection devices switched on” was rejected.
- The North Korea article was excluded as non-relevant.
- Approved `live-feed-v3.json` was published and is now the Dagster default.
- The DW quote “I bring with me the solidarity of the Hungarian people. We stand with Ukraine against the Russian aggressor.” was approved with speaker Peter Magyar and section `war_intensity`.
- Anadolu was retired from active collection on 2026-11-28. Its approved article and two labels remain unchanged; `data/retired_sources/anadolu.json` is evaluation-only.

Final measured results are produced by `mq eval --gold-set live-feed-v3 --full`. All acceptance
checks pass, including `article_recall=0.92`. The Le Monde and Suspilne articles remain relevant
without approved quote labels; adding labels there is optional expansion, not a governance blocker.
