"""High-confidence picks, in plain words.

The ranking model (models/ticker_model.py) orders stocks against each other; on its own that is right
about 51% of the time, and showing its top 10 every day as "BUY" overstated what it knows. This module
sits on top of it and answers the question a person actually asks: "if I buy this and hold it for a
week (or three months), how often has a call like this made money?"

  evidence     for every stock and day, what was known before the open: the model's rank, the stock's
               trend, how calm it is, how the whole market is doing, how often the model has been right
               on this stock, whether earnings are due
  confidence   a small logistic model per horizon turns that evidence into two chances: the stock ends
               the holding period higher, and it beats the average stock. It is fitted walk-forward:
               every number it gives for a day comes from a fit that saw only earlier, finished periods
  the bar      a call is shown as a pick only above a confidence bar. The bar is the lowest one at which
               past calls (again, only earlier ones) gained at least `target_hit` of the time. If no bar
               qualifies, there are no picks that day, and the page says so
  replay       the same rule run over history exactly as it would have been issued. Its record is the
               "how often were these right" figure shown next to every pick, and the weekly scorecard

Writes artifacts/picks.json (the home page) and artifacts/views/<A-Z>.json (every stock's short- and
long-term read, used by the stock page).

    python -m stockgpt.picks            # rebuild from the stored panel inputs and predictions
"""
from __future__ import annotations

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
    feats: tuple[str, ...]
    step: int                     # train on every `step`-th day (labels overlap, so adjacent days repeat)
    skip_earnings: bool           # leave out stocks that report inside the hold


WEEK = Horizon("week", "1 week", 5, "r_fwd5",
               ("s5", "s1", "trend50", "trend200", "ret126", "vol", "off_high", "mkt50", "mkt200", "mkt_ret5",
                "mkt_vol", "own", "beta", "ret5", "ret20"), 2, True)
QUARTER = Horizon("quarter", "3 months", 63, "r_fwd63",
                  ("lt", "s5", "trend50", "trend200", "ret126", "vol", "off_high", "mkt50", "mkt200", "mkt_vol",
                   "beta", "growth", "margin", "value"), 5, False)
HORIZONS = (WEEK, QUARTER)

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
        "r_fwd63": np.log(c.shift(-62) / o),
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


# ---------------------------------------------------------------------------------------- confidence
class Calibrator:
    """Logistic model on standardised evidence. Missing evidence counts as average."""

    def __init__(self, feats: tuple[str, ...]):
        self.feats = list(feats)

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "Calibrator":
        from sklearn.linear_model import LogisticRegression
        A = X[self.feats].astype(np.float64)
        self.mu, self.sd = A.mean().values, A.std().replace(0, 1).fillna(1).values
        import warnings
        with warnings.catch_warnings():                    # newer scikit-learn renames C; the result is the same
            warnings.simplefilter("ignore", FutureWarning)
            self.m = LogisticRegression(C=0.05, max_iter=300).fit(self._z(A), y)
        return self

    def _z(self, A: pd.DataFrame) -> np.ndarray:
        return np.nan_to_num(np.clip((A.values - self.mu) / self.sd, -4, 4), nan=0.0)

    def predict(self, X: pd.DataFrame) -> np.ndarray:
        return self.m.predict_proba(self._z(X[self.feats].astype(np.float64)))[:, 1]

    def pushes(self, X: pd.DataFrame) -> np.ndarray:
        """How far each piece of evidence moves each row away from the average call (log-odds)."""
        return self._z(X[self.feats].astype(np.float64)) * self.m.coef_[0]


def blocks(n_days: int, refit: int, start: int) -> list[int]:
    return list(range(start, n_days, refit))


def walk_forward(ev: pd.DataFrame, h: Horizon, refit: int = 63, start: int = 400, progress=None):
    """Chance of a gain and of beating the market for every row, each from a fit on earlier, finished
    holds only. Returns the two series and the newest pair of fitted models."""
    day = ev.index.get_level_values("date")
    dates = day.unique().sort_values()
    pos = pd.Series(np.arange(len(dates)), index=dates).reindex(day).values
    usable = ev["liquid"].values & ev[list(h.feats[:1])].notna().all(axis=1).values
    out = {t: pd.Series(np.nan, index=ev.index, dtype=float) for t in ("up", "beat")}
    models = {}
    for b in blocks(len(dates), refit, start):
        cut = b - h.days - 2                                   # every training hold ended before the block starts
        tr = usable & (pos < cut) & (pos % h.step == 0)
        te = (pos >= b) & (pos < b + refit)
        for t in ("up", "beat"):
            y = ev[f"{t}_{h.key}"].values
            rows = tr & ~np.isnan(y)
            if rows.sum() < 5000 or len(np.unique(y[rows])) < 2:
                continue
            models[t] = Calibrator(h.feats).fit(ev[rows], y[rows])
            if te.any():
                out[t][te] = models[t].predict(ev[te])
        if progress:
            progress(b)
    return out["up"], out["beat"], models


def select(day_rows: pd.DataFrame, bar: float, cfg, h: Horizon) -> pd.DataFrame:
    """The picks for one day: tradable stocks above the bar that are also more likely than not to beat
    the market, strongest first, at most two per sector."""
    x = day_rows[day_rows["liquid"] & (day_rows["p_up"] >= bar) & (day_rows["p_beat"] >= cfg.min_beat)]
    if h.skip_earnings and "days_to_earn" in x:
        x = x[~x["days_to_earn"].between(0, h.days)]
    if x.empty:
        return x
    x = x.assign(rank_key=x["p_up"] + x["p_beat"]).sort_values("rank_key", ascending=False)
    if "sector" in x:
        x = x[x.groupby("sector").cumcount() < cfg.per_sector]
    return x.head(cfg.max_picks)


def choose_bar(hist: pd.DataFrame, cfg, h: Horizon) -> tuple[float | None, list[dict]]:
    """The lowest bar at which earlier picks gained often enough. `hist` holds finished holds only."""
    table, bar = [], None
    for t in cfg.bars:
        picks = hist.groupby(level="date", group_keys=False).apply(lambda d: select(d, t, cfg, h))
        n = len(picks)
        hit = float(picks[f"up_{h.key}"].mean()) if n else None
        table.append(dict(bar=t, picks=int(n), gained=hit,
                          beat=float(picks[f"beat_{h.key}"].mean()) if n else None))
        if bar is None and n >= cfg.min_history and hit is not None and hit >= cfg.target_hit:
            bar = t
    return bar, table


def replay(ev: pd.DataFrame, h: Horizon, cfg, refit: int = 63, lookback: int = 504):
    """The rule as it would have run: for each block of days the bar is set from earlier finished holds,
    then that block's picks are taken with it. Returns the picks (with outcomes where the hold has
    finished), the bar in force for the newest day, and the table behind that bar."""
    day = ev.index.get_level_values("date")
    dates = day.unique().sort_values()
    have = ev["p_up"].notna().groupby(level="date").any()
    first = int(np.argmax(have.reindex(dates).fillna(False).values)) if have.any() else len(dates)
    out, bar, table = [], None, []
    for b in blocks(len(dates), refit, first + 126):
        known_to = dates[max(0, b - h.days - 1)]
        hist = ev[(day < known_to) & (day >= dates[max(first, b - lookback)]) & ev["p_up"].notna() & ev[f"up_{h.key}"].notna()]
        bar, table = choose_bar(hist, cfg, h)
        if bar is None:
            continue
        end = dates[b + refit] if b + refit < len(dates) else dates[-1] + pd.Timedelta(days=1)
        blk = ev[(day >= dates[b]) & (day < end)]
        blk = blk[blk["p_up"].notna()]
        if len(blk):
            out.append(blk.groupby(level="date", group_keys=False).apply(lambda d: select(d, bar, cfg, h)).assign(bar=bar))
    picks = pd.concat(out) if out else ev.iloc[:0].assign(bar=np.nan)
    return picks, bar, table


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
        return t.format(cents=f"{v * 100:.0f} cents") if v > 0 else f"It loses {abs(v) * 100:.0f} cents on each dollar of sales before interest and tax"
    if key == "value":
        return t.format(pe=f"{v:.0f}") if 0 < v < 500 else None
    return None


def reasons(model: Calibrator, rows: pd.DataFrame, n_liq: int, top: int = 6) -> list[list[dict]]:
    """For each row: the evidence that moved its chance most, in words, with whether it helped."""
    push = model.pushes(rows)
    out = []
    for i, (_, r) in enumerate(rows.iterrows()):
        items = []
        for j in np.argsort(-np.abs(push[i])):
            k = model.feats[j]
            text = _phrase(k, r, n_liq)
            if text and abs(push[i][j]) > 0.01:
                items.append(dict(key=k, label=SAY[k][1], text=text + ".", helps=bool(push[i][j] > 0), weight=round(float(abs(push[i][j])), 3)))
            if len(items) == top:
                break
        out.append(items)
    return out


def risks(r: pd.Series, h: Horizon, mkt: dict) -> list[dict]:
    """What could go wrong, each from a number on file."""
    out = []
    def add(level, text):
        out.append(dict(level=level, text=text))
    dte = r.get("days_to_earn")
    if pd.notna(dte) and 0 <= dte <= 15:
        add("high" if dte <= h.days else "medium",
            f"The company reports earnings {'today' if dte == 0 else 'in about %d trading day%s' % (dte, 's' if dte != 1 else '')}. Stocks often make their biggest move of the quarter on that day, in either direction.")
    v = r.get("vol")
    if pd.notna(v):
        wk = float(v) * np.sqrt(h.days)
        add("high" if v >= 0.035 else "medium" if v >= 0.02 else "low",
            f"A normal move over {h.label} is about {_pct(wk, 0)} up or down. $1,000 invested would typically swing by about ${wk * 1000:,.0f}.")
    w = r.get("worst_week" if h.key == "week" else "worst_quarter")
    if pd.notna(w) and w < -0.03:
        add("high" if w < (-0.15 if h.key == "week" else -0.35) else "medium",
            f"Its worst {'week' if h.key == 'week' else 'three months'} in the past {'year' if h.key == 'week' else 'two years'} was a fall of {_pct(w)}.")
    b = r.get("beta_raw")
    if pd.notna(b) and b >= 1.4:
        add("medium", f"It moves about {b:.1f}% for every 1% the market moves, so a bad day for the market is a worse day for this stock.")
    if pd.notna(r.get("off_high")) and r["off_high"] >= 0.3:
        add("medium", f"It is {_pct(r['off_high'])} below its high of the past year. Stocks that have fallen this far often keep falling.")
    if pd.notna(r.get("trend200")) and r["trend200"] < -0.05:
        add("medium", "The price is below its 200-day average, which is what a longer downtrend looks like.")
    if mkt.get("state") == "falling":
        add("medium", "Most stocks are falling at the moment. In past falling markets, buy calls were right less often.")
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
    """How the rule's own past picks did, as issued: totals, by year, and the latest finished weeks."""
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
                                       gained=bool(r[f"up_{h.key}"] > 0), confidence=float(r["p_up"]))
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


def lessons(old: dict, rec: dict, cfg, h: Horizon, bar, table) -> list[dict]:
    """What the backtest showed and what was changed because of it. Every line carries its number."""
    out = []
    def add(found, number, change):
        out.append(dict(found=found, number=number, change=change))
    w, y = old.get("week") or {}, old.get("year") or {}
    if y.get("calls"):
        add("The old daily calls were close to a coin flip.",
            f"Past year: {y['made_money'] * 100:.0f}% of {y['calls']:,} calls made money. Last week: {w.get('made_money', 0) * 100:.0f}% of {w.get('calls', 0)}.",
            "A call is now shown only above a confidence bar that earlier calls had to clear. On a day when nothing clears it, the page shows no picks.")
        if y.get("beat_market") is not None and y.get("made_money") is not None:
            add("\"Right\" used to mean \"did better than the average stock\", not \"went up\".",
                f"Past year: {y['beat_market'] * 100:.0f}% beat the average stock, yet a buy that fell 3% on a day the market fell 4% was counted as right.",
                "A pick now counts as right only if the stock itself ends the holding period higher, after trading costs.")
    d = old.get("down_days") or {}
    if d.get("buys") and y.get("buys_up") is not None:
        add("On days the market fell, the buy list fell with it.",
            f"{d['sessions']} falling days in the past year: buys were up on {d['buys_up'] * 100:.0f}% of calls, average {d['buy_avg'] * 100:+.1f}% against the market's {d['market'] * 100:+.1f}%.",
            "The state of the whole market is now part of every call's confidence, so fewer or no buys are shown while most stocks are falling.")
    if y.get("buy_beta") and y.get("buy_vol") and (y["buy_beta"] >= 1.15 or (y.get("buy_ret5") or 0) <= -0.01):
        add("The buy list leaned on jumpy stocks" + (" that had just fallen." if (y.get("buy_ret5") or 0) <= -0.01 else "."),
            f"Average buy: moves {y['buy_beta']:.1f}% per 1% market move, {y['buy_vol'] * 100:.1f}% on a normal day, and was {y['buy_ret5'] * 100:+.1f}% over the week before.",
            "How jumpy a stock is and whether it is in an uptrend both feed the confidence figure now.")
    if y.get("beat_market") is not None:
        extra = (y["beat_market"] - 0.5) * 100
        add("One trading day is too short for the signal to beat noise and costs.",
            f"On a single day the model's ranking was right {y['beat_market'] * 100:.1f}% of the time against the average stock: {extra:+.1f} calls in 100 better than a coin.",
            "Picks are held for a week or for about three months, and short-selling calls are no longer shown as recommendations.")
    if rec.get("picks"):
        add(f"The new rule, replayed over history as it would have been issued ({h.label} hold).",
            f"{rec['picks']:,} picks from {rec['since']}: {rec['gained'] * 100:.0f}% gained, average {rec['avg_return'] * 100:+.1f}% against {rec['market'] * 100:+.1f}% for the average stock; {rec['beat'] * 100:.0f}% beat it.",
            f"The bar in force today is {'%d%%' % round(bar * 100) if bar else 'not met, so no picks are shown'}. It is re-derived every run from finished calls only, and rises on its own if recent picks miss.")
    return out


# ---------------------------------------------------------------------------------------------- build
def _bucket_stats(ev: pd.DataFrame, h: Horizon) -> pd.DataFrame:
    """Measured outcomes by confidence band: of earlier calls scored like this, how many gained."""
    x = ev[ev["liquid"] & ev["p_up"].notna() & ev[f"up_{h.key}"].notna()]
    band = (x["p_up"] * 40).round() / 40
    g = x.groupby(band)
    return pd.DataFrame(dict(n=g.size(), gained=g[f"up_{h.key}"].mean(), beat=g[f"beat_{h.key}"].mean(),
                             avg=g[h.ret].apply(lambda s: float(np.expm1(s).mean()))))


def _measured(stats: pd.DataFrame, p: float) -> dict:
    """The record of the confidence band `p` falls in, widened to neighbours until it has 300 cases."""
    if stats.empty or not np.isfinite(p):
        return dict(gained=None, n=0)
    order = np.argsort(np.abs(stats.index.values - p))
    n = w = b = 0.0
    for i in order:
        r = stats.iloc[i]
        n += r["n"]; w += r["n"] * r["gained"]; b += r["n"] * r["beat"]
        if n >= 300:
            break
    return dict(gained=float(w / n) if n else None, beat=float(b / n) if n else None, n=int(n))


def _label(ms: dict, pick: bool, base: float) -> str:
    """The word on the stock page. It follows what was measured for calls scored like this one, not the
    raw score: a score whose past cases did no better than any stock gets no direction."""
    g, bt = ms.get("gained"), ms.get("beat")
    if g is None or ms.get("n", 0) < 300:
        return "No view"
    if pick:
        return "Likely to rise"
    if g >= base + 0.03 and bt >= 0.5:
        return "Leans up"
    if g <= base - 0.06 and bt < 0.5:
        return "Likely to struggle"
    if g <= base - 0.03 and bt < 0.5:
        return "Leans down"
    return "No clear edge"


def build(panel: pd.DataFrame, preds: pd.DataFrame, tables: dict, log=print) -> dict:
    cfg = SETTINGS.picks
    meta = tables["tickers"].set_index("ticker")
    cols = ["r_oc"] if "r_oc" in panel else []
    ev = evidence(panel, preds, tables["prices"])
    for c_ in cols:
        ev[c_] = panel[c_]
    ev["sector"] = meta["sector"].reindex(ev.index.get_level_values("ticker")).fillna("").values
    # beta as a number people can read (the panel's beta is a rank)
    from .scanner import market_betas
    day = ev.index.get_level_values("date")
    dates = day.unique().sort_values()
    scan = dates[-1]
    betas = market_betas(tables["prices"], scan)
    ev["beta_raw"] = np.nan
    tk_scan = ev.index.get_level_values("ticker")[day == scan]
    ev.loc[day == scan, "beta_raw"] = betas.reindex(tk_scan).values
    today = ev[day == scan]
    n_liq = int(today["liquid"].sum())
    mkt = market_state(today.iloc[0]) if len(today) else dict(state="unknown", line="")

    out = dict(for_date=str(scan.date()), made_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
               market=mkt, scanned=n_liq, target_hit=cfg.target_hit, horizons={})
    views: dict[str, dict] = {}
    for h in HORIZONS:
        log(f"picks: {h.label} confidence, walk-forward")
        ev["p_up"], ev["p_beat"], models = walk_forward(ev, h)
        if "up" not in models:
            out["horizons"][h.key] = dict(label=h.label, days=h.days, bar=None, picks=[], watch=[], avoid=[], record=dict(picks=0),
                                          none_reason="Not enough history yet to measure confidence.")
            continue
        hist_picks, bar, table = replay(ev, h, cfg)
        # the bar for today uses every finished hold up to now
        fin = ev[ev["p_up"].notna() & ev[f"up_{h.key}"].notna() & (day >= dates[max(0, len(dates) - 504 - h.days)])]
        bar, table = choose_bar(fin, cfg, h)
        rec = record(hist_picks, h)
        stats = _bucket_stats(ev, h)
        base = float(fin.loc[fin["liquid"], f"up_{h.key}"].mean()) if len(fin) else 0.5
        today = ev[day == scan]
        scored = today[today["p_up"].notna()]
        why = dict(zip(scored.index.get_level_values("ticker"), reasons(models["up"], scored, n_liq)))

        def card(t: str, r: pd.Series) -> dict:
            ms = _measured(stats, float(r["p_up"]))
            S = float(r["prev_close"]) if pd.notna(r.get("prev_close")) else None
            return dict(ticker=t, name=meta.at[t, "name"] if t in meta.index else t, sector=r["sector"], price=S,
                        horizon=h.label, days=h.days, confidence=float(r["p_up"]), beat=float(r["p_beat"]),
                        measured=ms, typical_move=float(r["vol"] * np.sqrt(h.days)) if pd.notna(r["vol"]) else None,
                        reasons=why.get(t, []), risks=risks(r, h, mkt))

        picks = select(scored, bar, cfg, h) if bar is not None else scored.iloc[:0]
        chosen = set(picks.index.get_level_values("ticker"))
        near = scored[scored["liquid"] & (scored["p_beat"] >= cfg.min_beat) & ~scored.index.get_level_values("ticker").isin(chosen)]
        if h.skip_earnings:
            near = near[~near["days_to_earn"].between(0, h.days)]
        near = near.nlargest(6, "p_up")
        weak = scored[scored["liquid"] & (scored["p_beat"] < 0.5)].nsmallest(6, "p_up")
        weak = weak[weak["p_up"] <= base - 0.03]
        if bar is None:
            best = max((x for x in table if x["picks"] >= cfg.min_history and x["gained"] is not None), key=lambda x: x["gained"], default=None)
            reason = (f"No confidence bar passed the test. The best one gained {best['gained'] * 100:.0f}% of the time over {best['picks']:,} past calls; "
                      f"the requirement is {cfg.target_hit * 100:.0f}%." if best else "Not enough finished calls yet to set a confidence bar.")
        elif picks.empty:
            top = float(scored.loc[scored["liquid"], "p_up"].max()) if len(scored) else float("nan")
            reason = (f"No stock clears the bar today. The strongest call is at {top * 100:.0f}% and the bar is {bar * 100:.0f}%. "
                      + ("Most stocks are falling, and buy calls have been right less often in falling markets." if mkt["state"] == "falling" else "Waiting is a position too."))
        else:
            reason = None
        from .sessions import SESSION
        sell = scan + (h.days - 1) * SESSION
        out["horizons"][h.key] = dict(
            label=h.label, days=h.days, buy_on=str(scan.date()), sell_on=str(pd.Timestamp(sell).date()),
            bar=bar, bars=table, base_rate=base, none_reason=reason,
            picks=[card(t, r) for (_, t), r in picks.iterrows()],
            watch=[card(t, r) for (_, t), r in near.iterrows()],
            avoid=[card(t, r) for (_, t), r in weak.iterrows()],
            record=rec, calibration=[dict(confidence=float(i), n=int(r["n"]), gained=float(r["gained"]), beat=float(r["beat"]))
                                     for i, r in stats.iterrows() if r["n"] >= 200])
        if h.key == "week":
            old = old_method(ev) if "r_oc" in ev else {}
            out["old_method"] = old
            out["lessons"] = lessons(old, rec, cfg, h, bar, table)
        for (_, t), r in scored.iterrows():
            ms = _measured(stats, float(r["p_up"]))
            v = views.setdefault(t, dict(ticker=t, as_of=str(scan.date()), liquid=bool(r["liquid"]),
                                         beta=float(r["beta_raw"]) if pd.notna(r["beta_raw"]) else None,
                                         daily_move=float(r["vol"]) if pd.notna(r["vol"]) else None))
            v[h.key] = dict(label=_label(ms, t in chosen, base), horizon=h.label,
                            confidence=float(r["p_up"]), beat=float(r["p_beat"]), measured=ms, base_rate=base, bar=bar,
                            pick=t in chosen, reasons=why.get(t, []), risks=risks(r, h, mkt))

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
                 picks={k: [dict(ticker=c["ticker"], confidence=c["confidence"], price=c["price"]) for c in h["picks"]] for k, h in out["horizons"].items()},
                 bars={k: h["bar"] for k, h in out["horizons"].items()})))
    vdir = ARTIFACT_DIR / "views"
    vdir.mkdir(exist_ok=True)
    shards: dict[str, dict] = {}
    for t, v in views.items():
        shards.setdefault(t[0] if t[0].isalpha() else "0", {})[t] = clean(v)
    for k, v in shards.items():
        (vdir / f"{k}.json").write_text(json.dumps(v, separators=(",", ":")))
    wk = out["horizons"].get("week", {})
    log(f"picks: {len(wk.get('picks', []))} for the week (bar {wk.get('bar')}), "
        f"{len(out['horizons'].get('quarter', {}).get('picks', []))} for three months; {len(views):,} stock views")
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
