# 03 — Sources and rights

This is the rights and route-evidence sheet: which sources are registered, which are enabled, and
what live access actually does. Approval and runtime health are separate facts.

## Registry authority

`data/sources/*.json` holds the authoritative source definitions. `data/sources.csv` and
`data/source_topic_routes.csv` are generated mirrors; `mq sources --action sync-csv` refreshes them
and `mq bootstrap` syncs the configs into Postgres. Route `path_prefixes` and
`max_articles_per_day` are JSON-only settings for brute routes and are not mirrored to CSV.

The active registry has **26 sources**. Twenty-three record `rights_status=license_held`; AP,
Guardian Open Platform and NYT APIs are `blocked` with empty licence references by operator decision
on 2026-11-29. Twelve sources are enabled (Reuters, BBC, Guardian, DW, Al Jazeera,
Interfax-Ukraine, Kyiv Independent, The Hindu, The Indian Express, TASS, Xinhua and Global Times).
Anadolu is retired from active collection and archived only for approved gold-set evaluation;
Yonhap is deleted. Tier 4 (3 sources) remains disabled. The grant scope is operator-attested; this
checkout cannot verify the legal grants. Reuters and BBC still mark translation rights as
unconfirmed. Of 28 route rows, 25 are approved; AP, Guardian Open Platform and NYT API routes are
disabled. Approval is separate from runtime health.
Counts are current as of 2026-11-29; route-health observations remain point-in-time evidence.

Operator first-hand sign-off was recorded on 2026-11-28 for the 12 enabled sources: Reuters, BBC,
Guardian, DW, Al Jazeera, Interfax-Ukraine, Kyiv Independent, The Hindu, The Indian Express, TASS,
Xinhua and Global Times. TASS, Xinhua and Global Times remain `claim_only=true`; sign-off permits
their material as labelled perspective, never as established fact. AP was blocked as unlicensed on
2026-11-29 and is not signed off.

Tiers are **category labels**, not priority or cadence. The mapping is:

| Tier | Count | Category |
| --- | --- | --- |
| 1 | 2 | Mandatories: Reuters, BBC |
| 2 | 2 | English sitemap/other: Al Jazeera, Interfax-Ukraine |
| 3 | 8 | English RSS-only outlets |
| 4 | 3 | Non-English (French/Ukrainian) |
| 5 | 11 | Non-usable: blocked, paywalled/partial, discovery-only or no-quotes |

`cadence_hours` is independent metadata: tier 1 declares 6 hours, all other tiers 24. It is not a
scheduler setting. Tier 5 groups every `availability_status` that cannot supply verified full text;
Reuters stays tier 1 as a mandatory source despite its blocked route.

## Mandatory sources

- **Reuters** — mandatory wire baseline, enabled. There is **no daily discovery route** today: the
  public `sitemap.xml` returned HTTP 401 and the route was removed, so `mq run --live` cannot collect
  Reuters until a licensed feed is supplied. For **backfill only**, archive discovery walks the dated
  HTML sitemap pages (`/sitemap/{ym}/{dd}/{part}/`, route `route-reuters-ukraine-brute`). A plain
  HTTP client still gets the DataDome 401 challenge; `--browser` runs the walk and article fetches in
  a real headful bundled-Chromium session so Reuters' own JavaScript clears it. The walk keeps
  world/business/markets links, screens them by compiled topic keywords before the full gate, caps
  matches at 100 per day, ends a day when a page adds no new URL, and retries one later part after a
  blocked page. The browser profile is local at `var/output/private/reuters-browser`, is headful by
  default (`headless=False`), injects no scripts and is never committed. Real Reuters quotes were
  collected through this route in bounded runs; individual 401/404 pages remain disclosed gaps. The
  separate `EXTRACTION_FALLBACK=rendered` path uses headless Chromium for JS-heavy articles and is
  not the Reuters route.
- **BBC News** — mandatory public broadcaster baseline, enabled. **Daily** discovery uses the RSS
  feed (`route-bbc-ukraine-default`, priority 90); **backfill** uses the archive sitemap index
  (`route-bbc-ukraine-archive-sitemap`, priority 100, backfill-only) so the lower-priority RSS route
  stays the daily feed. Article text is fetched from the original publisher, not the feed, and
  non-news sections are excluded before fetch. Both routes are approved, but translation rights are
  unconfirmed.

Archive and full backfill runs fail closed when every expected mandatory source contributes zero
quotes. Daily live runs degrade with disclosed gaps when mandatory sources were checked but simply
had no relevant quotes; they still fail when mandatory coverage is missing or every mandatory
collector errors. A source with no daily feed is disclosed as `no_daily_feed` without a collector
exception. A tier or source filter that excludes the mandatory baseline is a scoped partial run.

## Collection strategy at a glance

| Source | Daily (`mq run --live`) | Backfill (`mq backfill … --execute --live`) | Language |
| --- | --- | --- | --- |
| BBC | Official RSS feed, priority 90 | Archive sitemap index, priority 100, backfill-only | en; translation rights unconfirmed |
| Reuters | No route — public sitemap 401, disclosed gap | Dated HTML sitemap walk with `--browser` | en; translation rights unconfirmed |
| Other 24 sources | Ten are enabled alongside BBC/Reuters; 14 are disabled pending runtime fixes or operator choice. Routes can be enabled only after approval. | Same archive walk on the approved route where one exists | en, fr, uk, ru and others; per-route rights |

### Daily collection: RSS first

A live run prefers each usable source's approved RSS/sitemap route. BBC is the working daily
example: `feeds.bbci.co.uk/news/rss.xml` supplies discovery metadata, then the original article page
is fetched under the T0 gate (HTTPS host allowlist, DNS pinning, rate limit, 10 MB cap) and parsed for
verification. Live mode never falls back to fixtures or third-party discovery. Reuters currently
has no approved daily feed, so its daily contribution is zero until a licensed endpoint is supplied;
that gap is disclosed rather than hidden.

### Backfill workarounds for the two mandatories

- **BBC**: the archive sitemap index at `bbc.co.uk/sitemaps/https-index-uk-archive.xml` is
  priority 100, lower than the RSS route, so daily discovery keeps using RSS while historical walks
  can reach older articles. `skip_stale_sitemap_children` avoids walking children older than the
  requested window.
- **Reuters**: the dated HTML sitemap walk is backfill-only. It filters `/world/`, `/business/` and
  `/markets/` paths, applies the compiled topic screen, caps at 100 matches per day, ends a day when
  a page adds no new article URL, and retries one later part after a blocked page. Plain HTTP gets
  the DataDome challenge, so add `--browser`. It runs Playwright's bundled Chromium (no system Chrome
  channel); install once with `uv sync --frozen --all-extras --group render` followed by
  `uv run playwright install chromium` (or `uv run python -m playwright install chromium`).
  Run via CLI or the Dagster `archive_backfill` asset (`browser: true`, `retry_partial: true`); see
  [05b — Collection](05b-collection.md#dagster-batch-backfill). Blocked pages stay in the manifest
  as gaps; only source-wide discovery breakdowns fail a batch.

### Other sources and languages

Most Tier 2 and 3 sources are **enabled**. AP remains Tier 5 and is blocked as unlicensed. Anadolu is
retired from active collection; Yonhap is deleted. Tier 4 remains disabled by operator choice.
Several enabled sources have live-verified routes (Guardian, DW, Al Jazeera, Interfax-Ukraine and
Global Times); Xinhua still has a known access gap. To enable another source after rights review:
set `enabled: true` and an approved route in `data/sources/<id>.json`, run
`mq sources --action sync-csv` and `mq doctor`, probe with
`mq sources --action probe --source-id <id> --live`, then canary a two- or three-day backfill before
widening the range. Approval and runtime health are separate facts; a probe grants no rights. Indian Express now
prefers its official world-section RSS over the fast-rotating homepage feed: a 2026-11-30 live
check found dated Ukraine entries on the world feed that the homepage feed had already dropped,
which explains the source's zero-discovery canary gap.

`language`, `requires_translation` and each route's `translation_rights_confirmed` carry the
language policy. `TRANSLATION_MODE` is `off`, `detect_only` or `translate`; `translate` requires a
pinned `LLM_PROVIDER`/`LLM_MODEL_SNAPSHOT`. The original quote text is preserved verbatim and any
English rendering is stored in a separate field. Models may suggest translations but never choose
quotes, verify them or bypass the source gate. Translation is a separate right: Reuters and BBC do
not confirm it. The operator approved translation rights on 2026-11-28 for `lemonde` fr,
`ukrainskapravda` uk, `suspilne` uk and `ria` ru; those routes now set
`translation_rights_confirmed=true`. Tier 2 and 3 are all English. The four non-English routes stay
disabled by operator choice, and `TRANSLATION_MODE=off` remains the runtime default.

## T0 rights gate

T0 is an implementation gate, not a clause in the brief. A source is usable only when:

- `enabled=true`;
- `rights_status` is `license_held` or `api_permitted`;
- `license_reference` is non-empty;
- `access_mode` is `licensed_database`, `official_api` or `public_rss_permitted`;
- `discovery_method` is enumerable and is not `web`.

The schema also requires state-controlled sources to be `claim_only`; the old tier-4 claim-only rule
was removed when tiers became category labels. Quote publication then depends on verification and
rights limits. A blocked fetch raises a configuration/T0 error; a source with no articles produces a
coverage gap.

## Routes and live access

The proof runner tested official public feeds and up to five articles per source on 2026-11-24. It
found 11 live-verified sources, 10 live-partial sources and seven fixture fallbacks; 19 sources
yielded quotes from live or fixture content. Live-verified sources were BBC, Guardian, DW, Al
Jazeera, Kyiv Independent, Suspilne, Interfax-Ukraine, Anadolu, The Hindu, Yonhap and Global Times.
Anadolu and Yonhap are historical entries in that proof report; they are no longer active sources.
A mandatory-source canary collected two BBC `live_feed` quotes while Reuters returned HTTP 401.
This is point-in-time evidence, not proof of completeness.

Known blockers include Reuters and AP HTTP 401, Bloomberg with no public feed, FT/Economist/NYT
paywalls or 403, Kyodo 404, RT timeout, Xinhua's stale HTTP-only feed, GDELT being discovery-only,
and Guardian API lacking a key. Some sources yield no verifiable quotes in sampled articles. The
proof report is written under `var/output/proof/`.

Live discovery in `mq run --live` and `mq backfill ... --execute --live` prefers each usable source's
official feed or sitemap; see [Collection strategy](#collection-strategy-at-a-glance) for the BBC and
Reuters split between daily and backfill routes. Per-page 401/404s are disclosed as gaps rather than
fatal errors. The validator probes registered feed URLs and classifies XML, JSON and HTML separately.
Redirects are rejected unless safe following is enabled. Archive and live fetches validate DNS and
pin the connection to the validated address while keeping the original Host and TLS SNI. Translation
policy is described in [Other sources and languages](#other-sources-and-languages).

## Claim-only material

Five active state-controlled outlets are claim-only perspective sources: RT, TASS, RIA Novosti,
Xinhua and Global Times. Their `claim_only` flag is independent of the tier categories —
TASS/Xinhua/Global Times are tier 3, while RT and RIA are tier 5. Their material may be shown only as
attributed perspective, never as an established fact. Source type, country, language and claim-only
flags travel with every quote.

## Admission and onboarding

`mq sources --action add` creates a disabled, pending-review config. `add --probe --live` and
`probe --source-id <id> --live` run bounded admission checks for robots/terms and route reachability;
they grant no rights and enable nothing. A probe with no feed URL or no sample article now fails
closed: robots.txt evidence alone cannot set `admission_ready`. `sources --action backfill --source-id <id>` needs a usable source and a positive `--max-cost`.

Human review still covers rights, access mode, canonical URLs, publication dates, bylines, archive
depth to 2026-10-01 and first-hand reporting. Legacy approved configs default to
`original_reporting_flag=first-hand`; newly scaffolded sources start as `unknown` until signed off.

## Offline replay

Every source has local fixtures. Offline runs replay them deterministically. Fixture replay is not a
rights workaround and is not evidence of live-source completeness. `mq sources` prints the current
gate state; `mq doctor` checks JSON, CSV and schema agreement.
