# What the research says, and what StockGPT takes from it

The goal is next-session (and next-week) direction for US stocks from news, events, competitors and
fundamentals. This problem has a large literature and several mature open-source frameworks. This file
maps the main findings to what is implemented, with the file where each lives.

## 1. How much is predictable

| Finding | Source | Consequence here |
|---|---|---|
| Daily cross-sectional rank IC of 0.03-0.05 is state of the art for price/volume models, and that is on Chinese A-shares, a less efficient market | Microsoft Qlib benchmarks (Alpha158 + LightGBM: IC ~0.045, rank IC ~0.047 on CSI300) | Our holdout IC of ~0.02 on liquid US names is in the expected range; an IC of 0.1 on real data would indicate a leak |
| Machine learning beats linear factor models mostly through nonlinear interactions; the gains come from momentum, liquidity and volatility signals; trees and shallow nets work best | Gu, Kelly, Xiu (2020), *Empirical Asset Pricing via Machine Learning*, RFS | Gradient-boosted trees with conservative settings + a ridge core; features rank-normalised per day (their preprocessing) |
| Most published anomalies shrink ~58% after publication and are weakest in large liquid stocks | McLean, Pontiff (2016), JF | Expect the public price signals to be weak in the liquid universe we trade; our own news is the differentiator |
| With hundreds of tested signals a t-stat of 2 is not enough; use t > 3 | Harvey, Liu, Zhu (2016), RFS | The research table reports t-stats; only t > 3 is treated as real |
| A backtest chosen as the best of N trials overstates its Sharpe; correct with the Deflated Sharpe Ratio; use purged, embargoed walk-forward | Bailey, López de Prado (2014); López de Prado (2018), *Advances in Financial ML* | `backtest.deflated_sharpe`; walk-forward with purge = label horizon; ablation holdout |

## 2. Signals that survive in the literature (implemented in `features.py`)

| Signal | Source | Feature |
|---|---|---|
| Intraday returns persist, overnight returns persist, and they reverse each other, for years | Lou, Polk, Skouras (2019), JFE, *A Tug of War* | `intra_5/20/60`, `over_5/20/60` (directly relevant: our target is open-to-close) |
| 12-month momentum, skipping the last month | Jegadeesh, Titman (1993) | `mom_12_1`, `mom_6_1` |
| One-month and one-week reversal | Jegadeesh (1990); Lehmann (1990) | `rev_1m`, `ret_5d_z`, `ret_1d_z` |
| Post-earnings-announcement drift | Bernard, Thomas (1989) | `eps_surprise`, per-ticker `tr_eps_surprise`, `days_since_earn` |
| Earnings announcement premium | Frazzini, Lamont (2007); Barber et al. (2013) | `days_to_earn`, `is_earnings` |
| Lottery stocks (high max daily return) underperform | Bali, Cakici, Whitelaw (2011) | `max_20`, `min_20` |
| Nearness to the 52-week high | George, Hwang (2004) | `dist_52w_high` |
| Idiosyncratic volatility and beta anomalies | Ang et al. (2006); Frazzini, Pedersen (2014) | `ivol_60`, `beta_60` |
| Illiquidity premium | Amihud (2002) | `amihud_20`, `turn_5_60` |
| Industry momentum and lead-lag between related firms | Moskowitz, Grinblatt (1999); Hou (2007) | `peer_ind_*`, `peer_corr_*` (`peers.py`) |
| Customer-supplier news travels slowly | Cohen, Frazzini (2008), *Economic Links and Predictable Returns* | `supply_news` from Sofo World's customer/supplier graph |
| Intra-industry information transfer at earnings | Foster (1981); Thomas, Zhang (2008) | `peer_*_earn_surp`, `peer_*_earn_react` |
| Price-volume technical features | Qlib Alpha158; Kakushadze (2016), *101 Formulaic Alphas* | `corr_pv_20`, `rsv_20`, `klen_5`, `vol_5_60` |

## 3. News and text (the part that needs Sofo World)

| Finding | Source | Consequence here |
|---|---|---|
| Media pessimism predicts next-day returns; firm-specific negative words predict earnings and returns | Tetlock (2007); Tetlock, Saar-Tsechansky, Macskassy (2008) | Overnight sentiment features; magnitude weighting |
| A supervised sentiment model on Dow Jones news gives a daily long-short Sharpe above 4 before costs; fresh news is priced within a day or two | Ke, Kelly, Xiu (2019), *Predicting Returns with Text Data* | Trade the open after overnight news; `news_abnormal` (novelty); hold 1 day |
| LLM embeddings of news beat dictionary sentiment in 16 markets | Chen, Kelly, Xiu (2022), *Expected Returns and Large Language Models* | `nlp/sentiment.py` ClaudeScorer (structured sentiment, materiality, event type) |
| GPT scores of headlines predict next-day returns; strongest in small caps and negative news; the newest version reports ~90% hit rate on the *initial* reaction, with drift afterwards | Lopez-Lira, Tang (2023-2025) | Same design: score headlines before the open; our backtest measures what is left after the open |
| News about economically linked firms is incorporated with a lag | Cohen, Frazzini (2008); Scherbina, Schlusche (2015) | Competitor and supply-chain news features |

## 4. Markets and macro

| Finding | Source | Consequence here |
|---|---|---|
| Market direction is barely predictable out of sample from macro variables | Welch, Goyal (2008), RFS | Index-fund page reports accuracy next to the naive "always up" rate; macro/political features are context |
| Trend filters (price vs 10-month average) cut drawdowns more than they add return | Faber (2007) | `above_200d` in the index-fund model |
| Policy uncertainty and geopolitical risk are measurable from newspapers | Baker, Bloom, Davis (2016); Caldara, Iacoviello (2022) | `sources/macro.py`; shown on the brief |
| Buying options earns a negative risk premium on average (implied > realised vol) | Coval, Shumway (2001); Bakshi, Kapadia (2003) | Option trades require calibrated EV above costs; most days the answer is no trade |
| Straddles before earnings have earned positive returns | Gao, Xing, Zhang (2018), JFQA | Earnings-straddle strategy, enabled once real IV history exists |

## 5. Open-source frameworks consulted

* **Qlib** (Microsoft): Alpha158/Alpha360 feature sets, LightGBM baseline, IC / rank-IC evaluation, top-k/drop-n portfolio. We use the same evaluation (IC, rank IC, top-k long/short) and part of Alpha158.
* **alphalens** (Quantopian): factor tear sheets: IC by horizon, quantile returns, turnover. Our decile and by-year tables follow it.
* **mlfinlab / *Advances in Financial ML***: purged k-fold, embargo, deflated Sharpe, meta-labeling.
* **Numerai**: era-wise (per-day) evaluation and rank targets; feature neutralisation.
* **FinBERT / FinGPT**: finance-tuned language models for sentiment; our scorer interface accepts any of them.
* **vectorbt / zipline / backtrader**: event-driven backtesting; we simulate at the open/close with explicit costs.

## 6. What this implies for trading

1. The edge from public price data is small in liquid US stocks. Expect IC 0.01-0.03, and expect it to pay only when turnover is low (multi-day holds) or costs are tiny.
2. The largest documented daily edge is fresh, firm-specific news scored well and traded at the next open. That is the Sofo World input.
3. Rank stocks against each other and trade a balanced long/short book; do not try to call the market.
4. Options amplify a directional edge but charge a volatility premium and a spread; use them only when the calibrated expected value clears costs (earnings and large news days).
5. Judge every result after costs, by year, and against the number of things tried.

## 7. Finding from the first live day (Nov 20, 2026): the book carried a market bet

On the first day recorded live, 4 of 20 calls were on track at midday while the S&P 500 was down
1.7% from its open. The ten buys had an average 60-day beta of 1.84 and the ten shorts 0.12: equal
dollars long and short, but not equal market sensitivity. After removing each stock's beta times the
market move, 7 of 20 were right, so beta explains part of the day, not all of it.

Checked on the 1,723 out-of-sample days of the walk-forward (same model, same predictions; only the
way stocks are picked changes; top and bottom 25, 3 bps a side, no leverage):

| Selection | Return a year | Sharpe | Worst drawdown | Book beta | Hit rate | Avg day when market < -1% | when > +1% |
|---|---|---|---|---|---|---|---|
| Raw score (before) | 2.9% | 0.27 | -44.2% | -0.29 | 51.7% | +56.8 bp | -56.4 bp |
| Score with beta removed | 2.8% | 0.31 | -35.1% | -0.14 | 51.4% | +25.9 bp | -23.9 bp |
| Matched inside beta fifths (now) | 2.4% | 0.29 | -34.7% | -0.11 | 51.3% | +19.0 bp | -17.7 bp |
| Beta fifths, sector-relative score | 1.0% | 0.16 | -35.4% | -0.10 | 51.3% | +15.7 bp | -15.6 bp |

The same three rules through the full simulation (2x gross, drawdown brake, same repaired prices):

| Selection | Total since 2020 | A year | Sharpe | Worst drawdown | Deflated Sharpe | 2026 |
|---|---|---|---|---|---|---|
| Raw score (before) | +14.2% | 2.0% | 0.21 | -70.7% | 0.11 | -13.4% |
| Score with beta removed | +24.1% | 3.2% | 0.25 | -59.4% | 0.13 | +2.5% |
| Matched inside beta fifths (now) | +27.6% | 3.6% | 0.28 | -57.8% | 0.14 | +14.0% |

What this says:

1. The raw book's market exposure is large and changes sign. On average it leaned against the market
   (it gained on down days and lost on up days); on Nov 20 it leaned with it. Either way, a day's
   result was driven more by the market's direction than by stock selection.
2. Removing beta from the score roughly halves that exposure and cuts the worst drawdown by about nine
   points, at no cost in return. It does not make the model more accurate: the hit rate stays near
   51.5%. This is risk control, not new skill.
3. Adopted: the day's stocks are split into five groups by beta and the strongest and weakest are
   taken inside each group, so every buy has a short of similar beta (`RiskConfig.beta_neutral`,
   `backtest.pick_sides`). Removing beta from the score alone balanced the books on average but left
   a gap of 0.9 on Nov 20 itself; matching bounds it every day (0.91 vs 0.84 on Nov 20). These are the
   15th and 16th variants tried on this data and are counted in the deflated Sharpe. The Today page
   states each book's beta before the open.
4. The proper fix is to train on a beta-adjusted target (the stock's move minus beta times the
   market's) rather than to neutralise afterwards. That needs a full walk-forward rerun and is the
   next model experiment.
5. The headline number is fragile. The raw rule was published at +52% since 2020 a few days earlier;
   rerun after the SEC listing refresh changed the universe from 2,591 to 2,545 stocks it gives +14%.
   Daily returns of the two runs correlate 0.99, yet small differences on a third of the days compound
   to that gap. No single total-return figure from this model should be relied on.
6. The same day exposed a data fault: a throttled price download had left Nov 9 to 11 with 1,838 of
   2,545 stocks. Eight of the twenty ideas issued on Nov 20 were built on those gaps. Price merges now
   add or replace single rows and never delete, an unfinished session is never stored, and the scan
   reports incomplete prices on the Today page (`alltickers.coverage`).

## 8. Events, speed, and the target (Nov 26, 2026)

**Event history.** `sources/events.py` reads every 8-K since 2015 with the second EDGAR accepted it:
479,014 filings by 5,999 companies; 28% before the open, 12% during trading, 61% after the close.

**Does reacting fast to an event pay?** (`artifacts/event_study.json`; returns against the market
over the same interval; 10 bp round trip.)

| Test | Cases | Before costs | After costs | t |
|---|---|---|---|---|
| Filed during trading, follow the first move, next hour (hourly bars, 2 years) | 597 | -0.1 bp | -10.1 bp | -0.0 |
| Same, to the close | 597 | -6.5 bp | -16.5 bp | -1.4 |
| Filed overnight, follow the opening gap, open to close (2019 to 2026) | 106,089 | +3.4 bp | -6.6 bp | 2.9 |
| Overnight results, gap up over 5%, next day | 5,354 | +13.2 bp | +3.2 bp | 2.5 |

Following the first reaction to the fact of an event is not profitable in liquid stocks: the move is
over by the time the filing is public (a press release usually precedes its 8-K by minutes). This
matches the literature on liquid names. What remains untested is the content of the news, which needs
an article history with true timestamps (Sofo World).

**Does the model improve with events and a market-adjusted target?** Holdout, trained before 2024,
tested 2024 to Nov 2026, liquid stocks, 6 bp round trip, top and bottom 25.

| Model | IC vs market-adjusted return | Beta-matched book | Sharpe | Worst drawdown | Hit rate |
|---|---|---|---|---|---|
| Before: target = stock minus average stock | 0.0118 (t 2.2) | -1.0 bp a day | -0.26 | -17% | 50.9% |
| Market-adjusted target | 0.0143 (t 2.8) | -0.4 | -0.13 | -16% | 51.0% |
| + company events | 0.0118 (t 2.2) | +1.6 | 0.44 | -14% | 51.1% |
| Both | 0.0155 (t 3.1) | +1.3 | 0.37 | -12% | 51.3% |
| Both, three models averaged (adopted) | 0.0148 (t 2.9) | +1.9 | 0.55 | -11% | 51.3% |

The gain is small and consistent by year (-0.2, +1.4, +4.8 bp a day in 2024, 2025, 2026). Adopted:
`ModelConfig.target = "z_b"`, `features.event_features` (k8_*). These are variants 17 to 20 on this
data; the deflated Sharpe counts them.

**A bug this exposed.** `pipeline.final_model` dropped the target column before training, so the model
used for the live scan silently trained on the raw open-to-close move while the walk-forward models
trained on the relative one. Every live scan up to Nov 20 came from a model the backtest never tested.
Fixed, with an assertion.

**Universe.** The model now covers every exchange-listed operating company trading above $1 with at
least $1M a day at some point: about 4,600 stocks, up from 2,534. Trading is still limited to the
liquid set; the rest are scored and graded.

**The two-minute loop** (`stockgpt/intraday.py`) polls the SEC real-time 8-K feed and, when connected,
Sofo World; stamps each item with a live price; marks it 30 and 60 minutes later and at the close; and
keeps a scorecard for three rules (follow the move so far, follow the tone, take the scan's side). It is
a test bench, not a strategy. Each cycle re-reads every Sofo World article found in the last two hours (`SOFO_WINDOW`),
because Sofo World does not match articles to companies in the order it finds them; each is judged once. The headline
has to name the company (`company_named`): Sofo World also matches aliases and ordinary words in the opening text. On
100 fresh articles judged by hand, 30 were about something else or only credited the company; of the 259 that pass the
first version of the check outside that sample, about 10 were. Copies of a story raise one alert per company. Alerts still waiting for a mark are kept beyond the 3,000.

An item older than 60 minutes when the loop first sees it (`MAX_AGE_MIN`) raises no alert, and neither does an
article that only uses the ticker's letters as an acronym (AEO, answer engine optimisation). A filing's age runs
from when the SEC released it: those accepted after 17:30 New York time come out at 06:00 the next working day.
Until Dec 15, 2026 neither check existed: of the 3,000 alerts then on file, all 1,547 from Sofo World were
articles at least 8 days old. Their records are not changed
(the file keeps the newest 3,000 alerts); the scorecard and median delay leave them out.

Results are measured from an entry a trade could have had: the live price for news seen in regular hours, and the
next session's opening price for news seen before the open or after the close, marked at that session's close. Until
Dec 15, 2026 an alert seen after 16:00 was measured from the 16:00 close, which credited the rules with the overnight
gap; one seen before the open was measured from the last print, for many stocks the previous close. Those alerts
keep their records, and the rules' averages leave them out.

Until the same date the loop saved a stock's own move as its result whenever it had no S&P 500 price, which was most of
the time. Those results are left out as well, so the scorecard starts almost empty; earlier readings of it mean nothing.

## 9. A new ranking model for holds of a day to a month (Dec 15, 2026)

**What was wrong.** On 2020 to 2023 the live one-day score had a rank correlation of 0.004 (t 1.5) with
returns once sector, size, volatility and market sensitivity were taken out, and the five-day score -0.005.
The five-day model mostly bought calm stocks and shorted jumpy ones. The 8-K features adopted in section 8
had also never reached the live model: the server job did not build `events.parquet`, and the feature code
skips a missing file without a word.

**What replaced it** (`horizon.py`). Prices from 2005 in place of 2019; 47 published signals as daily ranks
among the 600 most traded stocks; targets over 1, 5, 10 and 21 sessions with sector, market sensitivity,
volatility and size removed by a daily regression, then ranked; half ridge, half boosted trees. `day` is the
one-day model, `swing` the average of the four.

**How it was chosen.** Signals and variants were compared on 2007 to 2023 only. The design and the rule for
shipping it (above zero and above the live model) were fixed before 2024 to 2026 was scored.

| Rank correlation x100, 2024 to Dec 11, 2026 | New | Live before |
|---|---|---|
| 1 session | 1.52 (t 4.0) | 0.85 (t 2.8) |
| 5 sessions | 2.45 (t 3.4) | -0.02 |
| 10 sessions | 2.30 (t 2.5) | -0.33 |
| 21 sessions | 2.00 (t 1.7) | -0.78 |

That window is not pristine: earlier work on this project had looked at it some 20 times, though not with
this model. It was read again while tracking down a coding error: the first production version trained on raw
returns, not their ranks, and scored 0.011 at one day. The fix restored the design already chosen.

**The books, on the app's own rules** (tradable stocks, 3 bp a side, Jan 2020 to Dec 2026). The swing book
now keeps a name until it leaves the best or worst quarter of the list; both columns use that rule.

| | Old scores | New scores |
|---|---|---|
| Swing, total | -73% (Sharpe -0.35, worst drop -80%) | +125% (Sharpe 0.53, worst drop -46%) |
| Swing by year, 2020 to 2026 | +4 -19 -12 -27 -34 -3 -21 | -1 -11 +11 +3 +23 +30 +40 |
| Day trade, total | -38% | +48%, of which 2020 gave +96%; four of the last five years lost |
| Options day trade | +37% on 50 trades | no trade passes the bar |

**What this does not show.** The swing book's chance of being a real edge after 45 variants (deflated Sharpe)
is 20%, against the usual bar of 95%. Buying the top 25 alone about breaks even after 10 bp: 50.2% of them beat
the average stock over a week, against 48.9% of all stocks. A three-month version was tested and not adopted
(0.9, t 0.5 on 2020 to 2023). The stock list is today's, so failed companies are missing. Results with 5 bp a
side or more, or with the cost of borrowing shares to short, would be lower.

## 10. Why the day trade loses, and a paper test of one fix (Dec 16, 2026)

**The edge is smaller than its cost, and it is gone minutes after the open.** The one-day score, 25 stocks a side,
open to close, against the market: 0.064% a trade before costs in 2012 to 2019, 0.100% in 2020 to 2023, 0.037% in
2024 to 2026. The backtest charges 0.06%. On the 59 sessions to Dec 14, 2026 (5-minute prices) the same trades made
0.057% bought at the open, 0.017% at 9:35 and nothing from 9:45. Fewer names, only jumpy or only large stocks, only
wild weeks, and holding overnight instead did not clear costs in all three periods.

**One thing did better: adding a bet against the opening gap.** Rank of the score minus rank of the gap (net of the
market, in units of the stock's normal move), 10 a side: 0.164%, 0.143% and 0.118% before costs in the three periods,
bought at the opening price. That price cannot be had after seeing the gap, so the number is too good. On the last
58 sessions, buying at 9:35 kept about half of it: 0.12% against 0.23%, or 0.02% after a 0.10% cost (t 0.2).

**The test** (`gaptrade.py`, paper only). Rules fixed before the first day: 10 a side, in at 9:35, out at the close,
0.10% round trip. Scores are stored before the open. Daily results vary by about 0.9%, so a true edge of 0.10% after
costs needs about 330 sessions to show (t 2), and would still look like a loss after 60 about one time in five. It is
dropped if it is clearly losing at any point from day 60 (t -2 or worse), or if it has not reached t 2 by day 330. Several years of minute prices would
answer the question sooner.

## 11. Both directions, and options that trade (Dec 16, 2026)

Every idea on the desk was a buy, and four of the five option ideas were on stocks whose contracts hardly trade.

**A fault behind the thin names.** From late November the tradable list was also filtered on recorded option data: one wide
after-hours quote dropped a stock for the day (Microsoft, Alphabet, AMD, Coca-Cola), while a stock with no option data at
all passed. The list fell from 600 to about 240 and the ideas moved to names like SUI and AHR, whose contracts had under
75 held open and gaps of 20% to 120% between bid and ask, against the 3% cost in the test. The option filter is gone from the
tradable list; contracts are checked one by one instead (`contracts.py`).

**Where options really trade.** 162 chains looked up on Dec 16 during market hours (nine steadier names per size band). Share of three-month calls with 500 or more
held open and a gap of 10% or less: 89% on the 50 most traded stocks, 44% on the next 50, 33% on the next 100, none from 201 to 300.
Weekly expiries two to three weeks out mostly failed everywhere, so the swing rule now uses monthly ones. One-year contracts
seldom change hands 20 times in a day. Ideas now come from the 50 most traded stocks only.

**On those 50 stocks the bought-option rules no longer pass** (same gate, average per trade): swing calls +0.5%, three-month calls
+2.7%, one-year calls +7.5%, each failing on a half of the record or on the number of good years. Wider sets of stocks gave
passes and failures in no clear pattern, with t values of about 1 or less. Shares of the same companies pass: +10.7%, 6 of 7 years.

**Betting on falls.** Tested with puts and by selling shares short, on the 50, 100 and 150 most traded stocks: weakest model score,
worst business numbers, worst six-month trend, and jumpy unprofitable companies; on all days, in falling markets, and after a 3%
rally. 96 tests, none passed. Puts lost 4% to 21% a trade. Short shares came out near zero over two weeks and mostly lost over
three months. On the index, 1999 to 2026: below the 50-day and 200-day averages, after 3% rallies, and with near-term fear above
later-term (VIX above VIX3M); index shorts, puts and inverse funds over 1, 5, 10 and 21 sessions. None passed.

**Buying index falls does pass.** After a 3% fall in 5 sessions, held 5 sessions, after costs, against buying on any day: QQQ +0.41%
(any day +0.07%), SPY +0.52% (+0.04%), TQQQ +2.02% (+0.63%), UPRO +1.89% (+0.51%). It also held with the index below its
200-day average. One trade in ten lost 12% to 14% or more in the 3x funds, and the worst lost 45% to 48% (March 2020): the
stop did not help, because prices opened below it. Calls on QQQ and SPY after the same falls did not pass.

Limits: the stock list is today's listed companies, which flatters buying and hurts shorting; option prices in the tests are
worked out, not recorded; many rules were tried, so a narrow pass means little. The down rules stay on the desk, marked as not passed, so
they can be watched.
