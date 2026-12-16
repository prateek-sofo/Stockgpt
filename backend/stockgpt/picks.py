"""High-confidence picks, in plain words.

The ranking model (models/ticker_model.py) orders stocks against each other; on its own that is right
about 51% of the time, and showing its top 10 every day as "BUY" overstated what it knows. This module
answers the question a person actually asks: "if I buy this and hold it, how often has a stock like
this been higher at the end?"

What was tried first, and dropped: a fitted confidence score (the model's rank, trend, the state of the
market) with a bar set from its own past calls. On real data, 2019 to 2026, its high scores did not
hold from one year to the next at any holding period, so nothing here is fitted.

  groups       every day each stock is placed in one of five groups by how much its price moves on a
               normal day (1 = the steadiest fifth of tradable stocks, 5 = the jumpiest)
  measured     for each group and holding period (1 week, 3 months, 1 year): the share of all past
               cases that ended higher, by the year the hold started, and the spread of results
  the rule     picks are profitable companies from the steadiest group, best business numbers first,
               at most two per sector
  the gate     the rule's picks are shown for a holding period only if, over history, they ended
               higher at least `target_hit` of the time AND at least `floor_year` of the time in every
               single start year. Otherwise the page shows no picks for that period and says why
  why          for each stock, the facts on file (trend, growth, profit, price paid, the model's rank)
               with what was measured for stocks in the same position; a fact is listed as helping or
               hurting only if the difference also showed up in most years

Writes artifacts/picks.json (the home page) and artifacts/views/<A-Z>.json (every stock's read for
each holding period, used by the stock page).

    python -m stockgpt.picks            # rebuild from the stored panel inputs and predictions
"""
from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from .config import ARTIFACT_DIR, SETTINGS

COST = 0.001                      # a call counts as "gained" only above 0.1% (in-and-out trading cost)


@dataclass(frozen=True)
class Horizon:
    key: str
    label: str                    # as a person would say it
    days: int                     # sessions held
    ret: str                      # column with the realised log return over the hold
    worst: str                    # column with the stock's own worst past period of this length


WEEK = Horizon("week", "1 week", 5, "r_fwd5", "worst_week")
QUARTER = Horizon("quarter", "3 months", 63, "r_fwd63", "worst_quarter")
YEAR = Horizon("year", "1 year", 252, "r_fwd252", "worst_year")
HORIZONS = (WEEK, QUARTER, YEAR)

GROUPS = {1: "among the steadiest fifth of stocks", 2: "steadier than most stocks", 3: "about average",
          4: "jumpier than most stocks", 5: "among the jumpiest fifth of stocks"}
# facts checked against outcomes: (column, what a high value is called, what a low value is called)
FACTS = ("trend200", "ret126", "off_high", "lt", "growth", "margin", "value", "s5", "ret20")

# How each piece of evidence is said. {v} is the stock's own number.
SAY = {
    "s5": ("The price-pattern model puts it {where} of all stocks for the coming week", "model rank"),
    "s1": ("The model's one-day view puts it {where} of all stocks", "one-day rank"),
    "lt": ("Its business numbers (growth, profit, debt, price paid for earnings) are {where} of all stocks", "business quality rank"),
    "trend50": ("The price is {pct} {above} its average of the past 50 days", "short-term trend"),
    "trend200": ("The price is {pct} {above} its average of the past 200 days", "long-term trend"),
    "ret126": ("Over six months the stock is {updown} {pct}", "six-month move"),
    "vol": ("On a normal day it moves about {move} up or down", "how jumpy it is"),
    "off_high": ("It trades {pct} below its highest price of the past year", "distance from the high"),
    "mkt50": ("The average stock is {pct} {above} its 50-day average", "market, short-term"),
    "mkt200": ("The average stock is {pct} {above} its 200-day average", "market, long-term"),
    "mkt_ret5": ("The average stock moved {signed} over the past week", "market, past week"),
    "mkt_vol": ("The market as a whole is moving about {move} a day", "market calm"),
    "own": ("On this stock the model's past weekly calls were right {share} of the time", "model's record on this stock"),
    "beta": ("It usually moves {beta} for every 1% the market moves", "sensitivity to the market"),
    "ret5": ("The stock moved {signed} over the past week", "past week"),
    "ret20": ("The stock moved {signed} over the past month", "past month"),
    "growth": ("Sales changed {signed} from a year earlier", "sales growth"),
    "margin": ("It keeps {cents} of each dollar of sales as operating profit", "profitability"),
    "value": ("Investors pay {pe} times a year of its profit", "price for earnings"),
}


# ------------------------------------------------------------------------------------------ evidence
def evidence(panel: pd.DataFrame, preds: pd.DataFrame, prices: pd.DataFrame) -> pd.DataFrame:
    """One row per stock and day: only things known before that day's open, plus the outcomes."""
    from .universe import liquid_mask
    px = prices.dropna(subset=["close"])
    c = px.pivot(index="date", columns="ticker", values="close").sort_index()
    o = prices.pivot(index="date", columns="ticker", values="open").reindex(c.index.union(pd.DatetimeIndex(prices["date"].unique()))).sort_index()
    c = c.reindex(o.index)
    pc = c.ffill(limit=5).shift(1)
    wide = {
        "trend50": pc / pc.rolling(50, min_periods=30).mean() - 1,
        "trend200": pc / pc.rolling(200, min_periods=120).mean() - 1,
        "ret126": pc / pc.shift(126) - 1,
        "ret5": pc / pc.shift(5) - 1,
        "ret20": pc / pc.shift(20) - 1,
        "off_high": 1 - pc / pc.rolling(252, min_periods=120).max(),
        "worst_week": (pc / pc.shift(5) - 1).rolling(252, min_periods=60).min(),
        "worst_quarter": (pc / pc.shift(63) - 1).rolling(504, min_periods=120).min(),
        "worst_year": (pc / pc.shift(252) - 1).rolling(1260, min_periods=120).min(),
        "r_fwd63": np.log(c.shift(-62) / o),
        "r_fwd252": np.log(c.shift(-251) / o),
    }
    keep = ["prev_close", "open_px", "r_fwd5", "rv20", "days_to_earn", "beta_60", "log_adv20", "log_opt_vol20", "atm_spread",
            "f_revenue_growth_yoy", "f_operating_margin", "f_pe_ratio"]
    ev = panel[[k for k in keep if k in panel]].copy()
    ev["liquid"] = liquid_mask(panel).values
    for k, w in wide.items():
        s = w.stack(future_stack=True)
        s.index.names = ["date", "ticker"]
        ev[k] = s.reindex(ev.index).astype(np.float32).values
    day = ev.index.get_level_values("date")
    liq = ev["liquid"].values

    # the market = the average tradable stock, built from the same closes
    r = np.log(c / c.shift(1))
    liq_w = ev["liquid"].unstack().reindex(index=c.index, columns=c.columns).fillna(False).astype(bool)
    m = r.where(liq_w).mean(axis=1).fillna(0.0)
    level = np.exp(m.cumsum()).shift(1)                       # known before the open
    mk = pd.DataFrame({"mkt50": level / level.rolling(50, min_periods=30).mean() - 1,
                       "mkt200": level / level.rolling(200, min_periods=120).mean() - 1,
                       "mkt_ret5": level / level.shift(5) - 1,
                       "mkt_vol": m.rolling(20, min_periods=10).std().shift(1)})
    for k in mk:
        ev[k] = mk[k].reindex(day).astype(np.float32).values

    ev = ev.join(preds[[k for k in ("mu", "mu5") if k in preds]])
    if "mu5" not in ev:
        ev["mu5"] = ev["mu"]
    g = ev[liq].groupby(level="date")
    ev["s5"] = g["mu5"].rank(pct=True).reindex(ev.index)
    ev["s1"] = g["mu"].rank(pct=True).reindex(ev.index)
    # stocks outside the tradable set are placed on the same scale as the tradable ones that day
    for s, col in (("s5", "mu5"), ("s1", "mu")):
        miss = ev[s].isna() & ev[col].notna()
        if miss.any():
            ref = ev.loc[liq, col].groupby(level="date")
            lo, hi = ref.quantile(0.02).reindex(day).values, ref.quantile(0.98).reindex(day).values
            ev.loc[miss, s] = np.clip((ev[col].values - lo) / np.where(hi > lo, hi - lo, np.nan), 0, 1)[miss.values]
    ev["vol"] = (ev["rv20"] / np.sqrt(252)).astype(np.float32)
    ev["beta"] = ev["beta_60"] if "beta_60" in ev else 0.0
    from . import longterm
    ev["lt"] = longterm.score(panel)["lt_score"].groupby(level="date").rank(pct=True).reindex(ev.index).astype(np.float32).values
    ev["growth"] = ev["f_revenue_growth_yoy"].clip(-1, 3) if "f_revenue_growth_yoy" in ev else np.nan
    ev["margin"] = ev["f_operating_margin"].clip(-2, 1) if "f_operating_margin" in ev else np.nan
    ev["value"] = (1 / ev["f_pe_ratio"].where(ev["f_pe_ratio"] > 0)).clip(0, 0.5) if "f_pe_ratio" in ev else np.nan   # earnings yield

    # where the stock stands among tradable stocks that day: steadiness group, and low/middle/high on each fact
    def cuts(col, qs):
        q = ev.loc[liq, col].groupby(level="date").quantile(qs).unstack()
        return [q[x].reindex(day).values for x in qs]
    v = ev["vol"].values
    ev["grp"] = np.where(np.isnan(v), np.nan, 1 + sum((v > c_).astype(int) for c_ in cuts("vol", [0.2, 0.4, 0.6, 0.8])))
    for f in FACTS:
        x = ev[f].values.astype(float)
        lo, hi = cuts(f, [1 / 3, 2 / 3])
        ev[f"b_{f}"] = np.where(np.isnan(x), np.nan, (x > lo).astype(int) + (x > hi).astype(int))
    ev["b_mkt200"] = np.where(ev["mkt200"].isna(), np.nan, (ev["mkt200"] >= 0) * 2.0)

    # outcomes: did it gain, and did it beat the average tradable stock, over each hold
    for h in HORIZONS:
        ret = ev[h.ret]
        mkt = ret[liq].groupby(level="date").mean().reindex(day).values
        ev[f"mkt_{h.key}"] = mkt
        ev[f"up_{h.key}"] = np.where(ret.notna(), (ret > COST).astype(float), np.nan)
        ev[f"beat_{h.key}"] = np.where(ret.notna(), (ret > mkt).astype(float), np.nan)

    # how often the model's weekly call on this stock has been right, counting only finished weeks
    call = np.sign(ev["s5"] - 0.5)
    right = ((call * np.sign(ev["r_fwd5"] - ev["mkt_week"])) > 0).astype(float).where(ev["r_fwd5"].notna() & ev["s5"].notna())
    gt = right.groupby(level="ticker")
    seen = gt.transform(lambda s: s.notna().cumsum().shift(WEEK.days + 1)).fillna(0)
    won = gt.transform(lambda s: s.fillna(0).cumsum().shift(WEEK.days + 1)).fillna(0)
    ev["own"] = ((won + 50) / (seen + 100)).astype(np.float32)      # pulled toward 50% until there is a record
    ev["own_n"] = seen.astype(np.int32)
    return ev


# ------------------------------------------------------------------------------------- measured rates
def _tally(x: pd.DataFrame, h: Horizon, min_year: int = 100) -> dict:
    """Outcomes of a set of finished holds: how often they ended higher, by start year, and the spread."""
    if x.empty:
        return dict(n=0, gained=None, years=[])
    r = np.expm1(x[h.ret].astype(float))
    yr = x.index.get_level_values("date").year
    years = [dict(year=int(y), picks=int(len(g)), gained=float(g[f"up_{h.key}"].mean()), beat=float(g[f"beat_{h.key}"].mean()),
                  avg_return=float(np.expm1(g[h.ret]).mean()), market=float(np.expm1(g[f"mkt_{h.key}"]).mean()))
             for y, g in x.groupby(yr) if len(g) >= min_year]
    worst = min(years, key=lambda d: d["gained"]) if years else None
    return dict(n=int(len(x)), gained=float(x[f"up_{h.key}"].mean()), beat=float(x[f"beat_{h.key}"].mean()),
                avg=float(r.mean()), p10=float(r.quantile(0.1)), median=float(r.median()), p90=float(r.quantile(0.9)),
                worst_year=worst["year"] if worst else None, worst_gained=worst["gained"] if worst else None, years=years)


def group_stats(ev: pd.DataFrame, h: Horizon) -> dict[int, dict]:
    """For each steadiness group: what happened to every tradable stock in it over this holding period."""
    x = ev[ev["liquid"] & ev[h.ret].notna() & ev["grp"].notna()]
    return {int(g): _tally(d, h) for g, d in x.groupby("grp")}


def fact_stats(ev: pd.DataFrame, h: Horizon) -> dict[str, dict[int, dict]]:
    """For each fact and each third of stocks (low, middle, high): how often they ended higher, how that
    compares with all stocks, and in what share of years the difference had the same sign."""
    x = ev[ev["liquid"] & ev[h.ret].notna()]
    up, yr = x[f"up_{h.key}"], pd.Series(x.index.get_level_values("date").year, index=x.index)
    base, base_y = float(up.mean()), up.groupby(yr).mean()
    out = {}
    for f in (*FACTS, "mkt200"):
        b = x[f"b_{f}"]
        out[f] = {}
        for k, m in up.groupby(b):
            by = up[b == k].groupby(yr[b == k]).agg(["mean", "size"])
            by = by[by["size"] >= 100]
            d = by["mean"] - base_y.reindex(by.index)
            diff = float(m.mean()) - base
            same = float((np.sign(d) == np.sign(diff)).mean()) if len(d) else 0.0
            out[f][int(k)] = dict(gained=float(m.mean()), n=int(len(m)), diff=diff, same_sign=same, years=int(len(d)))
    out["_base"] = base
    return out


def select(rows: pd.DataFrame, cfg) -> pd.DataFrame:
    """The rule, for one day or many: tradable, in the steadiest group, profitable, with business numbers
    on file; best business numbers first, at most `per_sector` from one sector, `max_picks` a day."""
    x = rows[rows["liquid"] & (rows["grp"] == 1) & (rows["vol"] >= cfg.min_daily_move) & rows["lt"].notna() & (rows["margin"] > 0)]
    if x.empty:
        return x
    x = x.assign(_t=x.index.get_level_values("ticker")).sort_values(["lt", "_t"], ascending=[False, True], kind="mergesort")
    d = x.index.get_level_values("date")
    x = x[x.groupby([d, x["sector"]]).cumcount() < cfg.per_sector]
    x = x[x.groupby(level="date").cumcount() < cfg.max_picks]
    return x.drop(columns="_t").sort_index(level="date", sort_remaining=False, kind="mergesort")


def gate(t: dict, cfg) -> tuple[bool, str | None]:
    """Does a record pass: often enough overall, in every start year, over enough years."""
    if not t.get("n") or len(t.get("years", [])) < cfg.min_years:
        return False, "There are not yet enough finished holds over enough years to test this."
    if t["gained"] < cfg.target_hit:
        return False, (f"Over all past cases the rule's picks ended higher {t['gained'] * 100:.0f} times in 100. "
                       f"The requirement is {cfg.target_hit * 100:.0f} in 100.")
    if t["worst_gained"] < cfg.floor_year:
        return False, (f"Over all past cases the rule's picks ended higher {t['gained'] * 100:.0f} times in 100, but for holds started in "
                       f"{t['worst_year']} only {t['worst_gained'] * 100:.0f} in 100 did. The requirement is at least {cfg.floor_year * 100:.0f} in 100 in every year.")
    return True, None


# -------------------------------------------------------------------------------------------- wording
def _pct(x: float, d: int = 0) -> str:
    return f"{abs(x) * 100:.{d}f}%"


def _phrase(key: str, r: pd.Series, n_liq: int) -> str | None:
    v = r.get({"growth": "f_revenue_growth_yoy", "margin": "f_operating_margin", "value": "f_pe_ratio"}.get(key, key))
    if v is None or pd.isna(v):
        return None
    v = float(v)
    t = SAY[key][0]
    if key in ("s5", "s1", "lt"):
        top = max(1, int(round((1 - v) * 100)))
        return t.format(where=f"in the top {top}%" if v >= 0.6 else f"in the bottom {max(1, int(round(v * 100)))}%" if v <= 0.4 else "in the middle")
    if key in ("trend50", "trend200", "mkt50", "mkt200"):
        return t.format(pct=_pct(v, 0 if abs(v) >= 0.1 else 1), above="above" if v >= 0 else "below")
    if key == "ret126":
        return t.format(updown="up" if v >= 0 else "down", pct=_pct(v))
    if key in ("vol", "mkt_vol"):
        return t.format(move=_pct(v, 1))
    if key == "off_high":
        return "It trades at or near its highest price of the past year" if v < 0.03 else t.format(pct=_pct(v))
    if key in ("mkt_ret5", "ret5", "ret20", "growth"):
        return t.format(signed=f"{v * 100:+.{0 if key == 'growth' else 1}f}%")
    if key == "own":
        n = int(r.get("own_n", 0) or 0)
        return None if n < 100 else t.format(share=f"{v * 100:.0f}%") + f" ({n:,} calls)"
    if key == "beta":
        b = float(r.get("beta_raw", np.nan))
        return None if not np.isfinite(b) else t.format(beta=f"{b:.1f}%")
    if key == "margin":
        if v >= 0.9:                                            # not a real margin: the filing's sales line is not comparable
            return None
        return t.format(cents=f"{v * 100:.0f} cents") if v > 0 else f"It loses {abs(v) * 100:.0f} cents on each dollar of sales before interest and tax"
    if key == "value":
        return t.format(pe=f"{v:.0f}") if 0 < v < 500 else None
    return None


def reasons(r: pd.Series, h: Horizon, gs: dict, fs: dict, n_liq: int, top: int = 6) -> list[dict]:
    """The facts about this stock that went with better or worse results for stocks in the same position,
    each with the measured numbers. Steadiness always comes first; a fact is listed only if the
    difference is at least two cases in 100 and had the same sign in two thirds of the years."""
    base, out = fs.get("_base", 0.5), []
    g = r.get("grp")
    if pd.notna(g) and int(g) in gs and gs[int(g)].get("gained") is not None and pd.notna(r.get("vol")):
        t = gs[int(g)]
        out.append(dict(key="vol", label="how jumpy it is", weight=1.0, helps=bool(t["gained"] >= base),
                        text=f"On a normal day it moves about {_pct(float(r['vol']), 1)} up or down: {GROUPS[int(g)]}. Stocks in that group were higher after "
                             f"{h.label} in {t['gained'] * 100:.0f} of 100 past cases, against {base * 100:.0f} for all stocks."))
    rest = []
    for f in (*FACTS, "mkt200"):
        b = r.get(f"b_{f}")
        st = fs.get(f, {}).get(int(b)) if pd.notna(b) else None
        if not st or abs(st["diff"]) < 0.02 or st["same_sign"] < 0.66 or st["years"] < 4:
            continue
        text = _phrase(f, r, n_liq)
        if text:
            rest.append(dict(key=f, label=SAY[f][1], weight=round(abs(st["diff"]), 3), helps=bool(st["diff"] > 0),
                             text=f"{text}. {'At times like that, stocks' if f == 'mkt200' else 'Stocks in that position'} were higher after {h.label} in {st['gained'] * 100:.0f} of 100 past cases, against {base * 100:.0f} for all stocks."))
    return out + sorted(rest, key=lambda d: -d["weight"])[:top - 1]


def risks(r: pd.Series, h: Horizon, mkt: dict) -> list[dict]:
    """What could go wrong, each from a number on file."""
    out = []
    def add(level, text):
        out.append(dict(level=level, text=text))
    dte = r.get("days_to_earn")
    if pd.notna(dte) and 0 <= dte <= 15:
        add("high" if h.key == "week" and dte <= h.days else "medium" if h.key != "year" else "low",
            f"The company reports earnings {'today' if dte == 0 else 'in about %d trading day%s' % (dte, 's' if dte != 1 else '')}. Stocks often make their biggest move of the quarter on that day, in either direction.")
    v = r.get("vol")
    if pd.notna(v):
        wk = float(v) * np.sqrt(h.days)
        add("high" if v >= 0.035 else "medium" if v >= 0.02 else "low",
            f"A normal move over {h.label} is about {_pct(wk, 0)} up or down. $1,000 invested would typically swing by about ${wk * 1000:,.0f}.")
    w = r.get(h.worst)
    if pd.notna(w) and w < -0.03:
        span = {"week": ("week", "year", -0.15), "quarter": ("three months", "two years", -0.35), "year": ("twelve months", "five years", -0.45)}[h.key]
        add("high" if w < span[2] else "medium", f"Its worst {span[0]} in the past {span[1]} was a fall of {_pct(w)}.")
    b = r.get("beta_raw")
    if pd.notna(b) and b >= 1.4:
        add("medium", f"It moves about {b:.1f}% for every 1% the market moves, so a bad day for the market is a worse day for this stock.")
    if pd.notna(r.get("off_high")) and r["off_high"] >= 0.3:
        add("medium", f"It is {_pct(r['off_high'])} below its high of the past year.")
    if pd.notna(r.get("trend200")) and r["trend200"] < -0.05:
        add("medium", "The price is below its 200-day average, which is what a longer downtrend looks like.")
    if mkt.get("state") == "falling":
        add("medium", "Most stocks are falling at the moment. A stock can end the holding period higher and still be lower for weeks or months on the way.")
    return out


def market_state(row: pd.Series) -> dict:
    a, b, v = row.get("mkt50"), row.get("mkt200"), row.get("mkt_vol")
    if pd.isna(a) or pd.isna(b):
        return dict(state="unknown", line="Not enough price history to describe the market.")
    if a < 0 and b < 0:
        state, line = "falling", "The average stock is below both its 50-day and 200-day average price: a falling market."
    elif a >= 0 and b >= 0:
        state, line = "rising", "The average stock is above both its 50-day and 200-day average price: a rising market."
    else:
        state, line = "mixed", "The market is mixed: the average stock is on opposite sides of its 50-day and 200-day averages."
    if pd.notna(v) and v >= 0.015:
        line += f" Daily swings are large (about {_pct(v, 1)} a day)."
    return dict(state=state, line=line, mkt50=float(a), mkt200=float(b), mkt_vol=float(v) if pd.notna(v) else None,
                mkt_ret5=float(row["mkt_ret5"]) if pd.notna(row.get("mkt_ret5")) else None)


# ------------------------------------------------------------------------------------------ scorecard
def _ret(x) -> float:
    return float(np.expm1(x))


def record(picks: pd.DataFrame, h: Horizon, weeks: int = 8) -> dict:
    """How the rule's picks did over history: totals, by start year, and the latest finished weeks."""
    done = picks[picks[h.ret].notna()]
    if done.empty:
        return dict(picks=0)
    d = done.index.get_level_values("date")
    gained, beat = done[f"up_{h.key}"], done[f"beat_{h.key}"]
    by_year = [dict(year=int(y), picks=int(len(g)), gained=float(g[f"up_{h.key}"].mean()), beat=float(g[f"beat_{h.key}"].mean()),
                    avg_return=float(np.expm1(g[h.ret]).mean()), market=float(np.expm1(g[f"mkt_{h.key}"]).mean()))
               for y, g in done.groupby(d.year)]
    wk = d.to_period("W-FRI")
    recent = []
    for w, g in list(done.groupby(wk))[-weeks:][::-1]:
        recent.append(dict(week_of=str(w.start_time.date()), picks=int(len(g)), right=int(g[f"up_{h.key}"].sum()),
                           avg_return=float(np.expm1(g[h.ret]).mean()), market=float(np.expm1(g[f"mkt_{h.key}"]).mean()),
                           calls=[dict(date=str(dd.date()), ticker=t, ret=_ret(r[h.ret]), market=_ret(r[f"mkt_{h.key}"]),
                                       gained=bool(r[f"up_{h.key}"] > 0))
                                  for (dd, t), r in g.iterrows()]))
    days_all = picks.index.get_level_values("date").nunique()
    return dict(picks=int(len(done)), since=str(d.min().date()), through=str(d.max().date()),
                gained=float(gained.mean()), beat=float(beat.mean()),
                avg_return=float(np.expm1(done[h.ret]).mean()), market=float(np.expm1(done[f"mkt_{h.key}"]).mean()),
                worst=float(np.expm1(done[h.ret]).min()), days_with_picks=int(days_all), by_year=by_year, recent=recent)


def old_method(ev: pd.DataFrame, sessions: int = 5, k: int = 10) -> dict:
    """What the previous screen showed (the model's top and bottom `k` every day, bought at the open and
    sold at the close), graded over the latest finished sessions and over the past year. This is the
    week backtest: it measures the complaint before anything is changed."""
    from .backtest import pick_sides
    x = ev[ev["liquid"] & ev["mu"].notna() & ev["r_oc"].notna()]
    dates = x.index.get_level_values("date").unique().sort_values()
    if not len(dates):
        return {}
    rows = []
    for d in dates[-252:]:
        day = x.xs(d, level="date", drop_level=False)
        top, bot = pick_sides(day, k)
        m = float(day["r_oc"].mean())
        for part, side in ((top, "BUY"), (bot, "SHORT")):
            for (dd, t), r in part.iterrows():
                rows.append(dict(date=dd, ticker=t, side=side, move=float(r["r_oc"]), market=m, beta=float(r.get("beta_raw", np.nan)),
                                 vol=float(r["vol"]), ret5=float(r.get("ret5", np.nan))))
    df = pd.DataFrame(rows)
    df["sgn"] = np.where(df["side"] == "BUY", 1, -1)
    df["made_money"] = df["sgn"] * df["move"] > COST
    df["beat"] = df["sgn"] * (df["move"] - df["market"]) > 0

    def tally(g):
        b, s = g[g["side"] == "BUY"], g[g["side"] == "SHORT"]
        return dict(calls=int(len(g)), made_money=float(g["made_money"].mean()), beat_market=float(g["beat"].mean()),
                    buys=int(len(b)), buys_up=float(b["made_money"].mean()) if len(b) else None,
                    buy_avg=float(np.expm1(b["move"]).mean()) if len(b) else None,
                    shorts=int(len(s)), shorts_down=float(s["made_money"].mean()) if len(s) else None,
                    short_avg=float(-np.expm1(s["move"]).mean()) if len(s) else None,
                    market=float(np.expm1(g.groupby("date")["market"].first()).mean()),
                    buy_beta=float(b["beta"].mean()) if len(b) else None, short_beta=float(s["beta"].mean()) if len(s) else None,
                    buy_vol=float(b["vol"].mean()) if len(b) else None, buy_ret5=float(b["ret5"].mean()) if len(b) else None)

    last = dates[-sessions:]
    week = df[df["date"].isin(last)]
    days = [dict(date=str(d.date()), **{k2: v for k2, v in tally(g).items() if k2 in ("calls", "made_money", "beat_market", "buys_up", "buy_avg", "short_avg", "market")})
            for d, g in week.groupby("date")]
    dn = df[df["market"] < -0.005]
    return dict(from_date=str(last[0].date()), to_date=str(last[-1].date()), week=tally(week), days=days,
                year=tally(df), year_sessions=int(df["date"].nunique()),
                down_days=dict(tally(dn), sessions=int(dn["date"].nunique())) if len(dn) else None,
                calls=[dict(date=str(r.date.date()), ticker=r.ticker, side=r.side, move=_ret(r.move), market=_ret(r.market), made_money=bool(r.made_money))
                       for r in week.sort_values(["date", "side"]).itertuples()])


def lessons(old: dict, hz: dict, cfg) -> list[dict]:
    """What the backtest showed and what was changed because of it. Every line carries its number.
    `hz` maps each horizon key to dict(h, base, groups, facts, rule, passes)."""
    out = []
    def add(found, number, change):
        out.append(dict(found=found, number=number, change=change))
    w, y = old.get("week") or {}, old.get("year") or {}
    if y.get("calls"):
        add("The old daily calls were close to a coin flip.",
            f"Past year: {y['made_money'] * 100:.0f}% of {y['calls']:,} calls made money. Last week: {w.get('made_money', 0) * 100:.0f}% of {w.get('calls', 0)}.",
            "The daily buy and short lists are no longer shown as recommendations. They remain under Advanced for anyone who wants them.")
        if y.get("beat_market") is not None and y.get("made_money") is not None:
            add("\"Right\" used to mean \"did better than the average stock\", not \"went up\".",
                f"Past year: {y['beat_market'] * 100:.0f}% beat the average stock, yet a buy that fell 3% on a day the market fell 4% was counted as right.",
                "A pick now counts as right only if the stock itself ends the holding period higher, after trading costs.")
    d = old.get("down_days") or {}
    if d.get("buys") and y.get("buys_up") is not None:
        add("On days the market fell, the buy list fell with it.",
            f"{d['sessions']} falling days in the past year: buys were up on {d['buys_up'] * 100:.0f}% of calls, average {d['buy_avg'] * 100:+.1f}% against the market's {d['market'] * 100:+.1f}%.",
            "Nothing is presented as a one-day trade any more.")
    wk = hz.get("week")
    if wk and wk["facts"].get("s5", {}).get(2):
        s5 = wk["facts"]["s5"][2]
        add("Over one week, the price model's favourites went up about as often as any stock.",
            f"Top third by the model's rank: higher after a week in {s5['gained'] * 100:.0f} of 100 cases, against {wk['base'] * 100:.0f} for all stocks ({s5['n']:,} cases).",
            "The model's rank is shown on each stock page as a fact with this number next to it. It does not decide the picks.")
    if wk and wk["groups"].get(1, {}).get("gained") is not None:
        best = max((g for g in wk["groups"].values() if g.get("gained") is not None), key=lambda g: g["gained"])
        add("For a one-week hold, no group of stocks went up often enough to call it high confidence.",
            f"Best group: {best['gained'] * 100:.0f} of 100 weeks. All stocks: {wk['base'] * 100:.0f}. Requirement: {cfg.target_hit * 100:.0f}.",
            "One-week picks stay empty until the rule passes the test. The page says so plainly.")
    have = [hz[k] for k in ("week", "quarter", "year") if k in hz and hz[k]["groups"].get(1, {}).get("gained") is not None]
    if len(have) >= 2:
        last = have[-1]
        g1, g5 = last["groups"][1], last["groups"].get(5, {})
        add("Two things raised the odds: a longer hold and a steadier stock.",
            "All stocks ended higher " + ", ".join(f"{x['base'] * 100:.0f} of 100 times after {x['h'].label}" for x in have)
            + f". After {last['h'].label}, the steadiest fifth: {g1['gained'] * 100:.0f} of 100, and {g1['worst_gained'] * 100:.0f} in its worst start year ({g1['worst_year']})"
            + (f"; the jumpiest fifth: {g5['gained'] * 100:.0f}, and {g5['worst_gained'] * 100:.0f} in its worst year." if g5.get("gained") is not None else "."),
            "Picks are now steady, profitable companies, and each holding period is tested separately.")
    for x in have:
        r = x["rule"]
        if r.get("gained") is not None:
            add(f"The pick rule, checked over every day of history ({x['h'].label} hold).",
                f"{r['n']:,} picks: {r['gained'] * 100:.0f} of 100 ended higher; worst start year {r['worst_year']} with {r['worst_gained'] * 100:.0f}. "
                f"In 1 case in 10 the result was {r['p10'] * 100:+.0f}% or worse.",
                "Passes the test, so picks are shown." if x["passes"] else "Does not pass the test, so no picks are shown for this holding period.")
    return out


# ---------------------------------------------------------------------------------------------- build
def _label(t: dict, pick: bool, ok: bool, base: float) -> str:
    """The word on the stock page, from what was measured for stocks in the same group."""
    g = t.get("gained")
    if g is None or t.get("n", 0) < 300:
        return "No view"
    if pick:
        return "Likely to rise"
    if ok or g >= base + 0.03:
        return "Leans up"
    if g < 0.47:
        return "Leans down"
    if g <= base - 0.03:
        return "Below-average odds"
    return "No clear edge"


def _measured(t: dict) -> dict:
    return {k: t.get(k) for k in ("gained", "beat", "n", "worst_year", "worst_gained", "p10", "median", "p90")}


def build(panel: pd.DataFrame, preds: pd.DataFrame, tables: dict, log=print) -> dict:
    from .scanner import market_betas
    from .sessions import SESSION
    cfg = SETTINGS.picks
    meta = tables["tickers"].set_index("ticker")
    ev = evidence(panel, preds, tables["prices"])
    if "r_oc" in panel:
        ev["r_oc"] = panel["r_oc"]
    ev["sector"] = meta["sector"].reindex(ev.index.get_level_values("ticker")).fillna("").values
    day = ev.index.get_level_values("date")
    dates = day.unique().sort_values()
    scan = dates[-1]
    betas = market_betas(tables["prices"], scan)              # beta as a number people can read (the panel's is a rank)
    ev["beta_raw"] = np.nan
    ev.loc[day == scan, "beta_raw"] = betas.reindex(ev.index.get_level_values("ticker")[day == scan]).values
    today = ev[day == scan]
    n_liq = int(today["liquid"].sum())
    mkt = market_state(today.iloc[0]) if len(today) else dict(state="unknown", line="")
    rule_all = select(ev[ev["liquid"]], cfg)                  # the rule on every day of history

    out = dict(for_date=str(scan.date()), made_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
               market=mkt, scanned=n_liq, target_hit=cfg.target_hit, floor_year=cfg.floor_year, horizons={})
    views: dict[str, dict] = {}
    hz: dict[str, dict] = {}
    for h in HORIZONS:
        log(f"picks: {h.label}, measuring")
        gs, fs = group_stats(ev, h), fact_stats(ev, h)
        base = fs["_base"]
        done = rule_all[rule_all[h.ret].notna()]
        rule = _tally(done, h)
        ok, why_not = gate(rule, cfg)
        hz[h.key] = dict(h=h, base=base, groups=gs, facts=fs, rule=rule, passes=ok)
        grp_ok = {g: gate(t, cfg)[0] for g, t in gs.items()}
        scored = today[today["grp"].notna()]
        cand = select(scored, dataclasses.replace(cfg, max_picks=cfg.max_picks + 6))
        picks = cand.head(cfg.max_picks) if ok else cand.iloc[:0]
        chosen = set(picks.index.get_level_values("ticker"))
        near = cand[~cand.index.get_level_values("ticker").isin(chosen)].head(6)
        g5 = gs.get(5, {})
        weak = scored[scored["liquid"] & (scored["grp"] == 5)].nlargest(6, "vol") if g5.get("gained") is not None and g5["gained"] <= base - 0.03 else scored.iloc[:0]

        def extra_risks(t: dict, r: pd.Series) -> list[dict]:
            x = risks(r, h, mkt)
            if t.get("p10") is not None and t["p10"] < -0.02:
                x.insert(0, dict(level="high" if t["p10"] < -0.25 else "medium" if t["p10"] < -0.10 else "low",
                                 text=f"In 1 of every 10 past cases, a stock like this was down {abs(t['p10']) * 100:.0f}% or more after {h.label}."))
            if t.get("worst_gained") is not None and t.get("gained") is not None and t["worst_gained"] < t["gained"] - 0.05:
                x.insert(1, dict(level="medium", text=f"The odds change with the times: for holds started in {t['worst_year']}, only {t['worst_gained'] * 100:.0f} of 100 such stocks ended higher."))
            return x

        def card(t: str, r: pd.Series, stat: dict) -> dict:
            return dict(ticker=t, name=meta.at[t, "name"] if t in meta.index else t, sector=r["sector"],
                        price=float(r["prev_close"]) if pd.notna(r.get("prev_close")) else None,
                        horizon=h.label, days=h.days, group=int(r["grp"]), measured=_measured(stat),
                        typical_move=float(r["vol"] * np.sqrt(h.days)) if pd.notna(r["vol"]) else None,
                        reasons=reasons(r, h, gs, fs, n_liq), risks=extra_risks(stat, r))

        sell = scan + (h.days - 1) * SESSION
        out["horizons"][h.key] = dict(
            label=h.label, days=h.days, buy_on=str(scan.date()), sell_on=str(pd.Timestamp(sell).date()),
            passes=ok, base_rate=base, none_reason=why_not,
            test=dict(gained=rule.get("gained"), worst_year=rule.get("worst_year"), worst_gained=rule.get("worst_gained"),
                      years=len(rule.get("years", [])), n=rule.get("n", 0)),
            groups=[dict(group=g, name=GROUPS[g], passes=grp_ok[g], **_measured(t)) for g, t in sorted(gs.items()) if t.get("gained") is not None],
            picks=[card(t, r, rule) for (_, t), r in picks.iterrows()],
            watch=[card(t, r, gs[1]) for (_, t), r in near.iterrows()],
            avoid=[card(t, r, gs[5]) for (_, t), r in weak.iterrows()],
            record=record(rule_all, h) if rule.get("n") else dict(picks=0))
        for (_, t), r in scored.iterrows():
            g = int(r["grp"])
            st = gs.get(g, {})
            v = views.setdefault(t, dict(ticker=t, as_of=str(scan.date()), liquid=bool(r["liquid"]),
                                         beta=float(r["beta_raw"]) if pd.notna(r["beta_raw"]) else None,
                                         daily_move=float(r["vol"]) if pd.notna(r["vol"]) else None, group=g, group_name=GROUPS[g]))
            pick = t in chosen
            v[h.key] = dict(label=_label(rule if pick else st, pick, grp_ok.get(g, False), base), horizon=h.label,
                            measured=_measured(rule if pick else st), base_rate=base, pick=pick, passes=ok,
                            reasons=reasons(r, h, gs, fs, n_liq), risks=extra_risks(rule if pick else st, r))
    old = old_method(ev) if "r_oc" in ev else {}
    out["old_method"] = old
    out["lessons"] = lessons(old, hz, cfg)

    def clean(o):
        if isinstance(o, dict):
            return {str(k): clean(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [clean(v) for v in o]
        if isinstance(o, (np.floating, float)):
            return None if not np.isfinite(o) else round(float(o), 5)
        if isinstance(o, np.integer):
            return int(o)
        if isinstance(o, np.bool_):
            return bool(o)
        return o

    out = clean(out)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / "picks.json").write_text(json.dumps(out, separators=(",", ":")))
    issued = ARTIFACT_DIR / "picks_issued"                 # a dated copy of what was shown; the first one for a day is kept
    issued.mkdir(exist_ok=True)
    if not (issued / f"{out['for_date']}.json").exists():
        (issued / f"{out['for_date']}.json").write_text(json.dumps(
            dict(for_date=out["for_date"], made_at=out["made_at"],
                 picks={k: [dict(ticker=c["ticker"], price=c["price"]) for c in h["picks"]] for k, h in out["horizons"].items()},
                 passes={k: h["passes"] for k, h in out["horizons"].items()})))
    vdir = ARTIFACT_DIR / "views"
    vdir.mkdir(exist_ok=True)
    shards: dict[str, dict] = {}
    for t, v in views.items():
        shards.setdefault(t[0] if t[0].isalpha() else "0", {})[t] = clean(v)
    for k, v in shards.items():
        (vdir / f"{k}.json").write_text(json.dumps(v, separators=(",", ":")))
    try:                                                   # the same evidence, as trade tickets for each way of trading
        from . import contracts, funds, trades
        made = trades.build(ev, tables, mkt, log=log, check=contracts.Checker(), funds=funds.load())
        try:                                               # the forward test follows the new tickets
            from . import paper
            acct = paper.step(made)
            log(f"paper account: {len(acct['positions'])} open, {len(acct['closed'])} closed")
        except Exception as e:
            log(f"paper account not updated: {e}")
    except Exception as e:                                 # never block the picks
        import traceback
        log(f"trades failed: {e}\n{traceback.format_exc()}")
    log("picks: " + ", ".join(f"{len(h['picks'])} for {h['label']}" + ("" if h["passes"] else " (test not passed)") for h in out["horizons"].values())
        + f"; {len(views):,} stock views")
    return out


def predictions(panel: pd.DataFrame) -> pd.DataFrame:
    """The model's out-of-sample scores, plus the live scans recorded since the last full backtest."""
    preds = pd.read_parquet(ARTIFACT_DIR / "oos_predictions.parquet")
    snaps = sorted((ARTIFACT_DIR / "learn" / "snapshots").glob("*.parquet"))
    have = set(preds.index.get_level_values("date").unique())
    extra = []
    for f in snaps:
        d = pd.Timestamp(f.stem)
        if d in have:
            continue
        s = pd.read_parquet(f, columns=None)
        s = s[[c for c in ("mu", "mu5") if c in s]]
        s.index = pd.MultiIndex.from_arrays([[d] * len(s), s.index], names=["date", "ticker"])
        extra.append(s)
    if extra:
        preds = pd.concat([preds, *extra]).sort_index()
    return preds[preds.index.isin(panel.index)]


if __name__ == "__main__":
    from .data.loader import load_all
    from .features import build_panel
    tables, source = load_all()
    if source == "user":
        from .sessions import add_pending_session
        from .sources.snapshots import load as load_snap
        tables["prices"] = add_pending_session(tables["prices"], load_snap("premarket"))
    panel = build_panel(tables)
    build(panel, predictions(panel), tables)
