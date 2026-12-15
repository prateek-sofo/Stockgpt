# StockGPT

News-driven trading desk: every morning before the open it reads overnight news, scores it, runs a per-ticker model on the liquid options universe, and produces ranked trade tickets for **day trades (shares)**, **options**, **earnings straddles**, plus a **long-term** ranking. Every strategy is walk-forward backtested with realistic costs.


## Picks: what the home page shows (December 2026)

The home page is now **Picks**: a short list of stocks, shown only for a holding period where the pick rule passed a
fixed test on history. Each stock opens a plain-language page: the read, why, risks, the one-week / three-month /
one-year view, what analysts say, insider trades and large holders. The trading desk, backtests and model pages are
under **Advanced** in the menu.

* **The rule** (`picks.py`): tradable, profitable companies from the steadiest fifth of stocks (smallest normal daily
  move), best business numbers first, at most two per sector, five a day. Nothing is fitted.
* **The test**: over every past day, the rule's picks must have ended the hold higher (after 0.1% cost) at least 60 times
  in 100 overall **and** at least 50 in 100 in every start year, over at least four years (`STOCKGPT_TARGET_HIT`,
  `STOCKGPT_FLOOR_YEAR`). If a holding period fails, the page shows no picks for it and prints the numbers.
* **Why** on each stock page: each fact on file (trend, growth, profit, price paid, the model's rank) with the measured
  share of stocks in the same position that ended higher; a fact is listed only if the gap is 2 in 100 or more and had
  the same sign in two thirds of years.
* **Street data** (`sources/street.py`, Yahoo Finance, kept 20 hours): analyst ratings, targets and rating changes,
  insider transactions of the past six months, the ten largest institutional holders. Shown as reported; not used in
  the picks because there is no history of it on file to test. Trades by members of Congress are not in this data.
* Every day's picks are written to `artifacts/picks_issued/<date>.json` so the record from here on is out of sample.

### What the real-data backtest showed (2019-01 to 2026-12, 600 tradable stocks a day)

The old daily top-10 buy / top-10 short lists, graded on whether the call made money: 48% of 5,040 calls over the
past year; 56% of 100 in the week of Dec 7 to Dec 11, 2026 (buys were up 34% of the time, shorts fell 78% of the
time, in a week the average stock fell). On the 67 falling days of the year the buys were up 31% of the time.

Share of cases that ended higher (after 0.1% cost), every tradable stock, every day:

| hold | all stocks | steadiest fifth | its worst start year | jumpiest fifth | its worst start year | the pick rule | its worst start year | test |
|---|---|---|---|---|---|---|---|---|
| 1 week | 52 | 53 | 51 (2026) | 49 | 46 (2022) | 53 | 48 (2026) | not passed |
| 3 months | 56 | 59 | 48 (2022) | 50 | 35 (2021) | 60 | 46 (2022) | not passed |
| 1 year | 61 | 67 | 54 (2022) | 52 | 17 (2021) | **68** | 50 (2021) | passed |

One-year pick rule: 8,705 finished picks, average +12.7% against +8.0% for the average stock, 58% beat it; one case
in ten ended at -17% or worse; the worst single pick lost 75%. The 2021 start year passes the 50-in-100 floor by a
fraction of a point.

Tried and dropped: a fitted confidence score (logistic on the model's rank, trend, volatility and the state of the
market, walk-forward) with a bar set from its own earlier calls. Its scores did not hold from year to year. One week:
calls scored 60%+ ended higher 43% of the time in 2021 and 77% in 2025, on 149 clustered days. Three months: calls
scored 62%+ ended higher 50% of the time against 55% for all stocks, and the top scores were the worst. A
cross-sectional version (ranks only) at 3, 6 and 12 months did no better than the steadiness group alone.

Limits: the rule was chosen in December 2026 after studying these same years, so the table is a fit to the past,
not an out-of-sample record. Eight start years is a short history and includes one long fall (2022). The universe is
today's listed companies, so stocks that were delisted are missing, which flatters every figure in the table.

## Security: what a public visitor can and cannot do

The API is read-only for visitors. Every answer is a file the pipeline already built or a short-lived copy of
a public quote; there are no accounts, no user input is stored, and no secret is held by the web process
(keys live in SSM and are read only by the refresh job). The limits, all in `backend/stockgpt/security.py`
and tested in `backend/tests/test_security.py`:

| Risk | What stops it |
|---|---|
| Anyone starting the 20 to 40 minute refresh (cost, load) | `POST /api/run` is off unless `STOCKGPT_REFRESH` allows it: `off` (default), `signed-in` (the AWS service: only requests the sign-in proxy marked with a verified email), `open` (`scripts/local.sh`, bound to 127.0.0.1). The job's output is shown only to those who may start it. |
| Reading files outside the results folder | Ticker, date and shard names are checked against a strict pattern, tickers must be on file, and the resolved path must stay inside the folder. |
| Using the server as a relay to Yahoo, or filling its disk | Only tickers on file reach another site; calls to other sites have a per-minute and a parallel ceiling for the whole server, and past it the stored copy is served. Caches are bounded. |
| Flooding | Per-address limits (240 requests a minute, 40 for live data; `STOCKGPT_RATE_PER_MIN`, `STOCKGPT_LIVE_PER_MIN`), URL and body size limits, a connection ceiling in uvicorn, and CloudFront keeps each answer for as long as its `Cache-Control` says. |
| Script injection through a news or filing link | Links from data are rendered only if they are http(s); the page's Content-Security-Policy allows scripts from this site only, no inline script, no framing. |
| Other sites reading the API from a browser | No CORS headers unless `STOCKGPT_CORS_ORIGINS` names an origin. |
| A break-in through the web process | It runs as an unprivileged user in a systemd sandbox that can write only under `/srv/stockgpt`; the box accepts connections only from CloudFront, and nginx rejects requests without the origin secret. |

`PUBLIC=1 infra/aws/deploy.sh web` opens the site to read without sign-in; without it, only the emails in
`infra/aws/users.txt` get in. CI (`.github/workflows/ci.yml`) runs the tests, the build, `pip-audit` and
`npm audit` on every push. To report a problem, open a GitHub security advisory on this repository.

## Run it locally (one command)

```bash
git clone https://github.com/prateek-sofo/Stockgpt && cd Stockgpt
scripts/local.sh demo     # synthetic market, ~5 min  -> http://localhost:8000
scripts/local.sh real     # real public data (SEC, Yahoo Finance, FRED): 1.5-3 h first time, ~16 GB RAM
scripts/local.sh serve    # restart the app on what was built last
```

Pages: **Picks** (home) · stock pages · Market mood · Day-trading desk · **Model Accuracy** (per-stock and index-fund backtests) · Backtest Lab (strategies,
research holdout, ablation, deflated Sharpe) · Growth Planner · Universe · Long-term · Data & Models.
Research basis: [docs/RESEARCH.md](docs/RESEARCH.md).

## Keep it live: the daily refresh

```bash
scripts/daily.sh tracker   # every listed ticker (10,400): prices, SEC filings, headlines, market summary. ~30 min
scripts/daily.sh scan      # tracker + today's model ideas (needs one earlier `scripts/local.sh real`)
scripts/daily.sh full      # weekly: refresh SEC bulk files, retrain, rerun the backtest
```

Run it from cron or launchd every weekday morning on a machine that stays on, and the app updates
itself. What it adds on top of the model:

* **Every listed ticker** (`sources/alltickers.py`): the SEC's full ticker list with one year of prices.
* **Every SEC filing, daily** (`sources/filings.py`): EDGAR's daily index, with each filing labelled in
  plain words (what it is, why it matters, good / bad / worth a look), including what each 8-K is about.
* **Headlines** (`sources/headlines.py`): per ticker and for the economy, policy and politics. Headline,
  publisher, time and link only.
* **Plain-language summaries** (`tracker.py`): a one-line read and a short list for every stock, and a
  Market page listing what helps the bull case and what the risks are, each with the number behind it.
  Every sentence comes from a fixed rule on a dated number or filing; nothing is free-written.

**One place scrapes.** Set `SOFO_WORLD_URL` and `SOFO_WORLD_KEY` (a Sofo World service key with the
`read` scope) and news, events, the competitor graph, financials and filings are pulled from Sofo
World's `/v1/exports` API, incrementally, on every run (`sources/sofo_api.py`); the scan pulls once
more just before it runs, so it sees articles up to that minute. `SOFO_DATABASE_URL` or
`SOFO_NEWS_URI` (database role, S3 dump) work as well (`sources/sofo_world.py`, `sofo_finance.py`).
The Sofo World side of the API is `infra/sofo-world/*.patch` until it is merged there.

**The scan is for the coming session.** The model scores the first trading day after the last close
on file, using every article published up to 09:00 ET that morning. Each
table switches over once Sofo World covers at least 1,500 listed companies and is current; until then
that table is read from the public source directly and the Today page says which is which. Prices and
rates are not in Sofo World's catalog yet. The full contract: `docs/SOFO_WORLD_DATA_REQUIREMENTS.md`.

## Quick start

```bash
pip install -r backend/requirements.txt
cd backend && python -m stockgpt.pipeline          # ~3 min: features, walk-forward backtest, scan, profiles
uvicorn stockgpt.api:app --port 8000                # API + UI (after building the UI)

cd ../frontend && npm install && npm run build      # UI is served by the API from frontend/dist
# or: npm run dev  (hot reload on :5173, proxies /api to :8000)
```

With no data in `data/raw/`, a synthetic market (300 fictional tickers, 3 years, ~200K headlines, hidden per-ticker behaviour) is generated so the whole stack runs end to end.

Daily job (cron at ~08:55 ET once your scraper has landed overnight news and premarket prices):

```bash
python -m stockgpt.pipeline --scan    # refit + morning brief, ~30s
python -m stockgpt.pipeline           # weekly: full retrain + walk-forward backtest
```

Deploy: `docker build -t stockgpt . && docker run -p 8000:8000 -v $PWD/data:/app/data stockgpt` (Fly.io, Render, Railway, ECS all work with this single container).

## Plug in your data

Drop parquet or CSV files named after each table into `data/raw/`. Full spec in `backend/stockgpt/data/schema.py`.

| table | required columns | notes |
|---|---|---|
| `news` | `published_at` (UTC), `ticker`, `headline` | one row per article × ticker; must be real publication time |
| `prices` | `date, ticker, open, high, low, close, volume` | optional `premarket` (09:00 ET print) |
| `tickers` | `ticker, name, sector` | |
| `earnings` | `ticker, report_date, timing` (BMO/AMC) | optional `eps_actual, eps_estimate`; include future dates |
| `fundamentals` | `ticker, report_date` + ratios | keyed by public date |
| `options` | `date, ticker, iv30, option_volume` | optional `iv_weekly, atm_spread_pct` (ORATS / ThetaData / Polygon) |

LLM news scoring: `STOCKGPT_LLM_SCORING=1` scores headlines with Claude via structured outputs (`nlp/sentiment.py`); defaults to the fast lexicon scorer.

## Real data: SEC + Sofo World + prices

```bash
cd backend
# 1. SEC (free): tickers + sectors, point-in-time XBRL fundamentals, earnings dates with BMO/AMC timing
curl -A "StockGPT research you@example.com" -o ../data/raw/sec/companyfacts.zip https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip
curl -A "StockGPT research you@example.com" -o ../data/raw/sec/submissions.zip  https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip
curl -A "StockGPT research you@example.com" -o ../data/raw/sec/company_tickers_exchange.json https://www.sec.gov/files/company_tickers_exchange.json
python -m stockgpt.sources.sec                      # ~4 min: 7.6k tickers, 150k filings, 134k earnings dates

# 2. Sofo World news + events (read-only role; from a machine that reaches the hub, e.g. the Mac tunnel :5434)
SOFO_DATABASE_URL=postgresql://<readonly>@127.0.0.1:5434/sofo_world python -m stockgpt.sources.sofo_world --since 2018-01-01

# 3. Daily prices (needs a key): Polygon grouped-daily = 1 request per day for all US stocks
POLYGON_API_KEY=... python -m stockgpt.sources.prices --provider polygon --start 2016-01-01
#    or TIINGO_API_KEY=... --provider tiingo, or --provider csv for files in data/raw/prices/

# 4. Merge into the contract and run
python -m stockgpt.sources.assemble --start 2018-01-01
python -m stockgpt.pipeline
```

Point-in-time guarantees: fundamentals are keyed by SEC *filing* date; earnings timing comes from the 8-K Item 2.02 acceptance timestamp (intraday releases count as after-close); Sofo World articles count from the later of publication and first crawl (capped at +6h), and dated events count from the next morning. Without an options feed, IV is estimated from realised volatility (flagged as `iv_source: estimated`), so option results are indicative until ORATS/ThetaData/Polygon options history is connected. EPS surprise uses year-ago EPS as the estimate until consensus estimates are connected.

## Running on AWS beside Sofo World (db-1)

Sofo World's company database (news, events, finance crawl) moves to **db-1** in us-east-2, a private instance. StockGPT
runs on its own instance in db-1's VPC and reads it with a read-only role, the same pattern as the Command Center's cc-1.
No inbound ports; the UI opens through an SSM tunnel. From the Mac (aws CLI signed in, hub tunnel on :5434):

```bash
infra/aws/deploy.sh box                                   # r7g.large, bucket, IAM role (stack "stockgpt", us-east-2)
SOFO_ADMIN_URL=postgresql://<admin>@127.0.0.1:5434/sofo_world \
  infra/aws/deploy.sh db <db-1 private IP> <db-1 security group id>   # read-only role, SG rule, SSM URL
infra/aws/deploy.sh release                               # build UI, ship HEAD, start API + timers
infra/aws/deploy.sh run full                              # first full data load + backtest (~1-2 h)
infra/aws/deploy.sh tunnel                                # http://localhost:8000
```

Schedule on the box: weekdays 08:40 New York time (prices update, Sofo World news, morning scan; every brief is kept in
S3 under `briefs/` as the live track record) and Sundays 06:00 (SEC bulk refresh, full retrain and backtest).

## How it works

1. **Point-in-time features** (`features.py`). Each article is assigned to the first 09:00 ET scan that could see it. Prices through the prior close, plus premarket. 63 features: overnight sentiment (magnitude-weighted), event types, abnormal news volume, gap vs. sector, vol, IV, IV rank, earnings timing and surprise, fundamentals.
2. **A model per ticker, with partial pooling** (`models/ticker_model.py`). Each ticker's own behaviour (news drift, gap follow-through vs. fade, day-to-day reversal, post-earnings drift) is estimated as a ridge-shrunk slope using only its past, pulled toward the market slope until it has enough evidence. The model applies each ticker's own coefficients through interaction terms. A ridge core plus LightGBM predict open-to-close return in vol units, and a second model predicts move size.
3. **Honest probabilities.** Confidence is shrunk by a calibration slope fitted on the model's own prior out-of-sample predictions.
4. **Trade construction** (`options.py`, `backtest.py`). Option P&L is integrated over the predicted move distribution for ATM and in-the-money strikes. Option EV is then corrected by its own realised track record (removes the winner's-curse bias of picking the highest-EV names).
5. **Risk.** Liquidity gate (price, $ volume, options volume, spread), quarter Kelly, ≤2% premium per trade, ≤8% per day, size halved after a −5% day.
6. **Walk-forward backtest.** Monthly refit, expanding window, 1-day embargo. Options priced with Black-Scholes on front-week IV, open IV marked up by the premarket gap, one session of theta, post-earnings IV crush, half-spread paid each side, commissions.

## Competitors, the political world, and daily snapshots

* **Competitors and peers** (`peers.py`): Sofo World's competitor / customer / supplier graph (exported with the
  news), SEC industry peers (4-digit SIC, widened when small) and return-correlation peers (top 10, re-estimated
  quarterly from past data). Features: peers' overnight news, peers' earnings surprises since the last close,
  peers' earnings-day reactions, customer/supplier news.
* **Political world and macro** (`sources/macro.py`): Economic Policy Uncertainty (daily, newspaper-based, FRED),
  Caldara-Iacoviello Geopolitical Risk (daily, acts and threats), rates and curve, credit spreads, breakevens,
  VIX, dollar, oil, gold, S&P 500, sector ETFs; GDELT theme timelines when GDELT allows. Shown on the brief.
* **Snapshots** (`sources/snapshots.py`): premarket prints before the scan (60-day backfill), and after the close
  the option chains (front-week and 30-day ATM IV, volume, spread) and consensus EPS. History free data does not
  have accumulates from the first day; the backtest uses real IV and consensus wherever recorded.

## Ranking model (since Dec 15, 2026)

`horizon.py` ranks stocks for holds of one day to one month from prices back to 2005, filings and financials.
Out of sample from 2020 to 2026: rank correlation 0.015 at one day and 0.018 at one week; the swing book built on
it made 12.5% a year after costs with a worst drop of 46%, against a loss for the previous model. The chance that
this is a real edge after all the variants tried is put at 20%, so it is unproven. Numbers and method:
docs/RESEARCH.md section 9. The server refits it on Sundays and scores the next session after each close.
It needs `data/raw/prices_history.parquet` (2005 to January 2019; kept in the project bucket under `data/`) and
`events.parquet`; without them the scan falls back to the older model and says so in the log.

The results below are from the earlier models.

## Real-data results (walk-forward, Jan 2020 → Nov 2026, 2,591 US companies, costs included)

Holdout ablation (`python -m stockgpt.ablation`, train < 2024, test 2024-01 → 2026-11, liquid names):

| target | features | IC | t | top-bottom decile, bps/day |
|---|---|---|---|---|
| raw open->close | price | 0.017 | 3.1 | 15 |
| raw | + earnings / fundamentals | 0.020 | 4.2 | 14 |
| raw | + competitors / peers | 0.019 | 3.9 | 12 |
| raw | + macro / political world | 0.016 | 2.3 | 20 |
| **vs market** | price + earnings / fundamentals | **0.021** | 3.1 | **25** |
| vs market | + macro / political world | 0.016 | 2.4 | 16 |

Market-direction model from the political world: 50.6% of sessions right vs 48.7% up-days (Sharpe 0.28): no edge.

**Model v3 (research-driven: 3-seed tree ensemble, stock-relative target, literature signals), full walk-forward
2020-01 -> 2026-11:** IC 0.018 (was 0.009); per-stock accuracy vs the market: median 51.0%, 51.7% on strong-signal
days; 426 of 2,588 stocks are significantly better than a coin flip where ~59 would be by luck. After costs the
25x25 daily long/short book returned +52% in total with Sharpe 0.35 and a -68% drawdown (2022: -47%, 2025: +81%);
its deflated Sharpe probability is 21%, well short of the 95% bar. The 5-day swing book and option day trades lost
money. Index funds: 50-53% next-session accuracy, at or below "always up" for most funds.

What this means: on prices, filings, earnings and the political world alone, the signal is real but small
(IC ~0.01-0.02). A daily market-neutral long/short book of the top/bottom names earns ~10-18 bps gross per day
and roughly 0-3 bps after 6 bps round-trip costs, with losing years; the backtested share and option strategies lose
money after costs. The missing input is company news (Sofo World); every feature and adapter for it is in place.

## Demo results (synthetic market, out-of-sample, Jan 2025 → Nov 2026)

| strategy | total | Sharpe | max DD | notes |
|---|---|---|---|---|
| Shares day trade | +200% | 1.9 | −15% | 53.6% win rate, profit factor 1.25 |
| Earnings straddles | +12% | 0.8 | −6% | ~1% risk per trade, selective |
| Options day trade | −3% | −0.1 | −16% | EV calibration cut trading to 90 trades |
| Long-term top quintile | +10.4%/yr vs −4.9% universe | IR 1.9 | | beat universe in 72% of months |

Signal: daily IC 0.050; top-minus-bottom decile ≈ 40 bps/day. Intraday long options did not overcome theta + spread + IV premium in this market; the system learned to mostly stay out. These numbers describe the synthetic market only. Rerun on real data to measure the real edge.

## Layout

```
backend/stockgpt/
  data/        schema (data contract), loader, synthetic market
  nlp/         lexicon + Claude news scorers
  features.py  point-in-time panel + per-ticker traits
  models/      hierarchical per-ticker model
  options.py   pricing, EV integration, Kelly
  backtest.py  walk-forward, simulation, metrics, Monte Carlo
  scanner.py   morning brief
  longterm.py  monthly fundamentals/news ranking
  pipeline.py  orchestration -> artifacts/*.json
  api.py       FastAPI + static UI
frontend/      React + Vite + Tailwind + Recharts
```

Research software. Not investment advice. Options can lose 100% of premium.
