# SignalDesk

A self-healing tracker for what governments, central banks and major companies officially publish. It collects every morning, scores items with rules you can read and edit, and shows everything in a web interface that works on a laptop or a phone.

It is a reading and research tool. It does not give financial advice.

```
 GitHub Actions (6:17 AM Eastern daily)              GitHub Pages
 ┌─────────────────────────────────────────┐          ┌──────────────────────┐
 │ sources.yaml ─► self-healing collector  │  commits │ docs/index.html      │
 │                  feed → alt URLs →      │ ───────► │ reads docs/data/*.json│
 │                  discovered feed →      │          │ Brief · Feed ·       │
 │                  layout-agnostic HTML   │          │ Signals · Sources ·  │
 │ themes.yaml  ─► rules engine (scores)   │          │ Method               │
 │ alerts.md    ─► GitHub issue if broken  │          └──────────────────────┘
 └─────────────────────────────────────────┘
```

## One-time setup (about 15 minutes, no coding)

1. **Create a GitHub account** at github.com if you don't have one.
2. **Create a new repository** named `signaldesk`. Make it **Public**: free GitHub Pages needs a public repo, and everything in it is already public information.
3. **Upload the files.** On the new repo page, click *uploading an existing file*, then drag in everything from this folder, including the hidden `.github` folder. Commit.
   - If the browser skips `.github`, create the file yourself: *Add file → Create new file*, name it `.github/workflows/scrape.yml`, and paste in that file's contents.
4. **Set your contact email** (SEC and BLS block anonymous scrapers): *Settings → Secrets and variables → Actions → Variables tab → New repository variable*. Name `CONTACT_EMAIL`, value your email. Use a variable, not a secret, because it goes into the User-Agent header those sites read.
5. **Allow the workflow to commit:** *Settings → Actions → General → Workflow permissions →* select **Read and write permissions** → Save.
6. **Turn on the website:** *Settings → Pages → Build and deployment → Source: Deploy from a branch → Branch: `main`, folder `/docs`* → Save.
7. **Optional keys.** The FRED key (free at fredaccount.stlouisfed.org) is only a backup for prices; add it as secret `FRED_API_KEY` if you want it. **Congress.gov key:** Get a free key at api.congress.gov (5,000 requests an hour). Add it under *Settings → Secrets and variables → Actions → Secrets tab → New repository secret*, named `CONGRESS_API_KEY`. This is a secret, unlike the email, because it's a credential. It turns on bill status updates and silent text-change detection. Everything else works without it.
8. **First run:** *Actions → Daily scrape → Run workflow*. It takes about 2 minutes. Your site goes live at `https://YOURNAME.github.io/signaldesk/`. Bookmark it on your phone; in Safari, *Share → Add to Home Screen* makes it open like an app.

After that, it runs every morning on its own.

## How the self-healing works

Each source has a ladder of strategies. The tracker tries them in order until one returns articles:

| Source type | Ladder |
|---|---|
| `feed` | the configured feed → `alt_urls` → feeds discovered on the home page (`<link rel="alternate">`, links ending in .rss or .xml, common paths like `/feed/`) → layout-agnostic HTML extraction |
| `html` | CSS selectors, if you set any → layout-agnostic extraction → feed discovery |
| `federal_register`, `sec_8k` | official JSON APIs, which rarely change |

**Layout-agnostic extraction** doesn't depend on class names, so a redesign doesn't break it. It removes navigation, headers and footers, then groups the remaining links by the shape of the page structure around them. A real article list repeats one shape many times, usually with a date beside each link. The tests include a full redesign of the Treasury list (new tags, new classes), and extraction still finds the right three articles.

**Learning:** when a fallback works on two runs in a row, it moves to the front of the line for that source. The Sources tab shows these learned fixes so you can copy them into `sources.yaml` permanently. When the original method works again, the workaround is dropped.

**Detection.** Each source gets a status:
- `ok` / `healed`: working, either by the primary method or a fallback.
- `degraded`: found less than 30% of its usual item count, which usually means the page changed under it.
- `stale`: no new items in 21 days.
- `failing`: every strategy failed. After 3 failed runs in a row, the workflow opens a GitHub issue, and GitHub emails you.
- `blocked`: the site's robots.txt forbids automated access. The tracker respects that and doesn't retry around it.

**Limits of self-healing:** it can't get past a login, a CAPTCHA or a site that blocks automated traffic outright. On 2026-11-27, both IMF feed addresses refused automated requests and the Bureau of Economic Analysis feed disallowed robots, so IMF ships as "experimental" and BEA is left out.

## Congress coverage and the quiet-publication detector

| What you asked for | Where it comes from | Timing |
|---|---|---|
| House and Senate floor transcripts | Congressional Record, via GovInfo | Usually the next day; corrected re-posts get flagged |
| Committee hearing transcripts | GovInfo hearings collection | Often months after the hearing |
| House committee meetings and markups | House Clerk repository, one feed per committee (19 committees) | Same day |
| Senate committee meetings | Senate schedule XML, with attached bill numbers | Same day |
| Pending legislation | GovInfo bill text versions (stage decoded from the version code), committee reports, enrolled bills, public laws; Congress.gov API if keyed | 1 to 2 days |
| White House | Presidential actions, briefings and statements, all news | Same day |

Congress doesn't publish "minutes." The Congressional Record is the official floor transcript, and printed hearings are the committee transcripts. Senate committees post video and testimony on their own websites, and there's no central feed for those.

**Quiet publications** compare *record* channels (which publish everything) against *press* channels (which publish what someone chose to promote). An item is marked quiet when:
- it moves a bill past introduction and no press item names that bill within 7 days,
- it was posted 30+ days after the date it covers,
- its wording or timestamp changed after first publication (the old wording is kept), or
- Congress.gov shows new bill text with no new recorded action.

Every rule is in `tracker/legis.py` and explained in the Method tab. A quiet flag is a lead to read, not proof that anything was hidden.

## Energy and UN coverage

| Source | What it adds | Status on 2026-11-27 |
|---|---|---|
| DOE Office of Science news | Research programs, national labs, isotopes, fusion, computing | Feed verified |
| DOE press releases, EERE, HGEO (hydrocarbons and geothermal), infrastructure news | Policy actions, technology programs, project awards | Listing pages verified; each run finds the page's own RSS link, or reads the page |
| OSTI.gov | DOE-funded research papers and technical reports added in the last 7 days | API parameters verified in OSTI's docs |
| Grants.gov, filtered to DOE | New funding opportunities | Experimental: address not yet confirmed |
| ARPA-E | High-risk energy technology programs | Experimental: page loads by script |
| UN press releases and meeting coverage | Secretary-General, General Assembly, Security Council, committee work | Feed verified |
| UN iLibrary | New UN publications (reports, studies, yearbooks) | Page verified; feed found each run |
| UN News (all, and economic development) | UN news stories | Experimental: refused our check |

The Energy Information Administration was left out because its robots.txt disallows automated access.

**Trend radar** (Signals tab): words and two-word phrases whose rate in titles jumped over the last 14 days compared with the 56 days before, by lens (Energy, United Nations, Congress, US federal, everything). It catches new technologies and programs before any theme lists them. **Grants and funding** lists funding opportunities and awards detected in titles across all sources.

## Take tab: the daily read

One page that turns everything else into plain sentences, using fixed rules (listed in the Method tab), not AI writing:
- **What I would research next:** the top three themes, with how many sources are on them and a first article to read.
- **Signals being talked about:** rising terms from the trend radar, by lens.
- **Where I see economic activity:** themes grouped into sectors, ranked by the week's total importance, naming the sources.
- **Markets in percentages:** S&P 500, Dow and Nasdaq (1 day, 1 week, 30 days, 1 year, from FRED), plus the crypto top 10 and a market-value-weighted 24-hour move.
- **What the whales are doing:** per ticker, counts of disclosed open-market buys and sells by corporate insiders and House members, with a flag if the company is also in FTC watch.

Index levels are copyrighted by S&P Dow Jones Indices and Nasdaq (FRED says reproduction needs permission), so the site publishes only percentage changes.

## Do I have to export anything by hand?

No. Every source is read automatically each morning, and nothing needs to be downloaded or exported. The only manual steps are the one-time setup clicks above, plus three optional decisions:

| What | Why it's manual | Needed? |
|---|---|---|
| Congress.gov key (`CONGRESS_API_KEY`) | Free sign-up tied to your email; enables bill status and silent text-change detection | Optional |
| FRED key (`FRED_API_KEY`) | Backup route for oil and rate prices | Optional |
| Senate trades | The Senate site requires each visitor to accept its terms; that acceptance is yours to give | Your decision |

To add a source later: open the Sources tab → Add a source → Generate YAML → Copy → Edit on GitHub → paste under `sources:` → Commit changes. It shows up after the next run (or tap *Actions → Daily scrape → Run workflow* to see it now).

## Nation tab: how the government measures itself

| Panel | Source | What it shows |
|---|---|---|
| Total public debt | Treasury Debt to the Penny (daily) | Total, held by the public vs. owed to trust funds, 30-day and 1-year change |
| Deficit, revenue, spending so far this fiscal year | Monthly Treasury Statement, table 9 | Compared with the same point last year (fiscal year starts October 1) |
| Where the money goes / comes from | Same | Spending by budget function and revenue by source, with links to related news |
| Average interest rate on Treasury debt | Treasury average interest rates | What the government pays to borrow |
| Largest agencies | USAspending.gov | Budget authority and share of the total |

## FTC watch and crypto (Money tab)

- **FTC watch:** FTC press releases and merger early-termination (HSR) notices, sorted by action type, with publicly traded companies matched by name (and pinned with `ftc_aliases`). Each row says why it matters, for example "Merger challenge: expect delay; the deal may be restructured or abandoned."
- **Crypto:** the top 10 projects by market value from CoinPaprika (free, no key), grouped by function: digital money, smart-contract platform, stablecoin, payments, exchange ecosystem, privacy, meme. Staked or wrapped copies of another coin (such as Lido Staked Ether) are skipped so the list counts distinct projects. CoinGecko was not used because its robots.txt disallows automated access.

## Markets tab: prices and trades

**Prices** (one snapshot per morning run, with history):

| Instrument | Source | Notes |
|---|---|---|
| Gold, silver, platinum, palladium | gold-api.com spot (free, no key) | Matched Bigdata.com futures within $0.10 on gold, 2026-11-27. The operator isn't named, so treat it as a convenience source. |
| WTI crude (US benchmark), Brent crude (international benchmark), Henry Hub natural gas | EIA spot prices via FRED (St. Louis Fed) | Usually 2 to 5 days behind. FRED's CSV download needs no key. |
| Fed funds rate, 10-year Treasury | FRED | |
| Brent minus WTI spread | computed | Brent price minus WTI price on the same day |

FRED dropped its gold and silver series in 2022 (the London bullion data owner pulled them), which is why metals come from elsewhere. An optional `FRED_API_KEY` secret adds the FRED API as a backup route.

**Corporate insider trades:** SEC Form 4 filings for every watchlist company, from the last 45 days. Shown with role, transaction code, shares, price, value and whether the trade was pre-scheduled under a Rule 10b5-1 plan. "Cluster buying" = 2+ insiders buying on the open market within 30 days.

**House member trades:** the House Clerk's daily-updated disclosure index and each member's Periodic Transaction Report PDF (e-filed PDFs are parsed; scanned paper filings are listed with a link). Members and committee assignments come from the community-maintained congress-legislators project. Each trade gets:
- a **committee overlap** level: 1 = the member sits on a committee whose jurisdiction covers the company's industry (`jurisdiction.yaml`, editable); 2 = that committee also met within 30 days of the trade. Broad committees (Appropriations, Budget, Rules, Ways and Means, Finance, Oversight) are shown but never counted.
- a **late filing** flag when the report came more than 45 days after the trade.

The overlap flag describes a coincidence of committee, industry and timing. It isn't evidence of wrongdoing.

**Legal note:** 5 U.S.C. 13107(c) makes it unlawful to obtain or use congressional financial disclosure reports for any commercial purpose other than news media, for credit ratings, or to solicit money. Personal research is fine; don't build a paid product on this data without legal advice.

**Senate trades are not included.** The Senate's disclosure site (efdsearch.senate.gov) requires each visitor to acknowledge those prohibitions before searching, and offers no bulk download. Automating that acknowledgment is your decision to make, so `senate_ptr` is switched off in `sources.yaml` until you decide.

## Adding and removing sources

Use the **Sources → Add a source** form in the interface. It generates the YAML block, and the *Edit on GitHub* button opens `sources.yaml` for you to paste it in. To remove a source, delete its block or add `enabled: false`. Prefer a feed whenever a site offers one; it is the most reliable option.

For corporate filings, edit the `watchlist` at the bottom of `sources.yaml`. CIK numbers are at sec.gov/edgar/searchedgar/companysearch.

## The inference rules (v1)

Everything lives in `themes.yaml`, and the interface's **Method** tab explains each number. In short:

- **Theme tagging:** weighted phrases. Title hits count 3×; each phrase counts once.
- **Importance** = source weight × doc-type boost × theme strength (capped at 10). This is a custom metric: it splits *who said it*, *what kind of document* and *what it's about* into three dials you can tune separately.
- **Signals per theme:** heat (this week's importance), momentum (this week vs. the theme's own 4-week average), breadth (distinct sources) and convergence (government, corporate and international together).
- **Flagged** = momentum ≥ 1.5 and at least 3 sources. During the first 35 days, these show as *early signals* because the baseline isn't trustworthy yet.

Every past item is re-scored on each run, so tuning a weight changes the whole history at once.

## Working on it locally (optional)

```bash
pip install -r requirements.txt
python -m pytest -q                 # 39 offline tests: healing, scoring, Congress, quiet detector, energy/UN, radar, prices, trades, fiscal, FTC, crypto
python -m tracker.run               # live run; set CONTACT_EMAIL first
python -m tracker.run --only ecb-press
python tests/make_demo.py && python tests/build_preview.py   # rebuild the offline demo
```

## Files

| Path | What it is |
|---|---|
| `sources.yaml` | The source registry and corporate watchlist |
| `themes.yaml` | Inference rules: themes, phrase weights, doc-type boosts, thresholds |
| `tracker/` | Collector (`fetch.py`, `adapters.py`), self-healing (`heal.py`), scoring (`infer.py`), Congress parsing, bill tracker and quiet detector (`legis.py`), entry point (`run.py`) |
| `docs/index.html` | The interface (one file, no build step) |
| `docs/data/` | Output written by each run: items, signals, health, state |
| `.github/workflows/scrape.yml` | The daily schedule |
| `tests/` | Offline tests and the demo builder |

## Good to know

- GitHub pauses scheduled workflows in public repos after 60 days without activity. The daily data commit counts as activity, so this shouldn't trigger. If it ever does, go to *Actions → Daily scrape → Enable workflow*.
- Scheduled runs can start a few minutes late when GitHub is busy.
- The archive keeps 120 days of items (set by `retention_days`).
