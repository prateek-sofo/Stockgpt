"""The ranking model for holds of one day to one month, trained on prices back to 2005.

What it replaces: a one-day model and a five-day model trained from 2019 only. Both chased targets that
could be met by simply preferring calm stocks, and the five-day one ranked stocks no better than chance.

  data      daily prices since 2005 (a frozen file up to January 2019, joined to the prices the app keeps),
            SEC filings with their publication time, and quarterly financials by filing date
  signals   47 published ones (reversal, momentum, overnight against daytime returns, reaction to earnings,
            volatility, profitability, share issuance ...), each turned into the stock's place among the
            600 most traded stocks that day. Every signal uses only days before the one it is for
  target    the return from the open over 1, 5, 10 and 21 sessions, with market sensitivity, volatility,
            size and sector taken out each day, so a good score cannot come from a hidden bet on any of them
  model     for each hold, half ridge regression and half boosted trees
  scores    `day`   = the one-day model
            `swing` = the average of the four, for holds of a week to a month

Chosen on 2012 to 2023; 2024 to 2026 was then scored once (docs/RESEARCH.md has every number).

    python -m stockgpt.horizon full     # test year by year, refit the live models, score the next session
    python -m stockgpt.horizon scan     # score the next session with the stored models
"""
from __future__ import annotations

import argparse
import json
import warnings
from functools import lru_cache

import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

from .config import ARTIFACT_DIR, DATA_DIR

warnings.filterwarnings("ignore", category=RuntimeWarning)
warnings.filterwarnings("ignore", category=UserWarning)

VERSION = "horizon-1"
DIR = ARTIFACT_DIR / "horizon"
HISTORY = DATA_DIR / "prices_history.parquet"      # 2005 to January 2019; never changes
HOLDS = (1, 5, 10, 21)
TRAIN_FROM, TEST_FROM = 2007, 2020
TOP = 600                                          # the most traded stocks a day: what it trains on and ranks against
SEEDS = 2
# One unit of score in the units the rest of the app uses (the stock's own normal move), measured on 2020-2023
DAY_SCALE, SWING_SCALE = 0.017, 0.014

LABELS = {
    "rev1": "Yesterday's move against the market", "rev5": "Past week's move", "rev5_res": "Past week's move against the market",
    "rev5_ind": "Past week's move against its industry", "rev21": "Past month's move", "rev21_ind": "Past month's move against its industry",
    "mom12_1": "One-year momentum", "mom6_1": "Six-month momentum", "resmom12_1": "One-year momentum against the market",
    "resmom6_1": "Six-month momentum against the market", "mom12_7": "Momentum from 7 to 12 months ago",
    "indmom1": "Its industry's past month", "indmom6": "Its industry's past six months", "indrev1d": "Its industry's move yesterday",
    "hi52": "How close it is to its one-year high", "lowvol": "How calm the stock is", "lowivol": "How calm it is apart from the market",
    "lowbeta": "How little it follows the market", "lowmax": "No recent price spike",
    "intra5": "Daytime moves, past week", "intra20": "Daytime moves, past month", "intra60": "Daytime moves, past three months",
    "over5": "Overnight moves, past week", "over20": "Overnight moves, past month", "over60": "Overnight moves, past three months",
    "tow60": "Daytime against overnight moves", "gap1": "Yesterday's opening gap", "intra1": "Yesterday's daytime move",
    "hvp": "Yesterday's trading volume", "hvp5": "Past week's trading volume", "amihud": "How easily trading moves its price",
    "season_m": "Same weeks in past years", "season_oc": "Its usual move on this weekday", "skew": "Lopsided daily moves",
    "trend200": "Price against its 200-day average", "ear": "Reaction to the last earnings report",
    "ear20": "Reaction to a report in the past month", "rev5_noearn": "Past week's move, no earnings involved",
    "earn_soon": "Earnings report due soon", "k8_20": "Company filings in the past month", "f_gross_margin": "Gross margin",
    "f_operating_margin": "Operating margin", "f_net_margin": "Net margin", "f_fcf_margin": "Cash kept from sales",
    "f_revenue_growth_yoy": "Sales growth", "f_eps_growth_yoy": "Profit growth", "noissue": "Not issuing new shares",
}
FEATURES = list(LABELS)


# ------------------------------------------------------------------------------------------------- data
def splice(base: pd.DataFrame, px: pd.DataFrame) -> pd.DataFrame:
    """Join the frozen history to the current prices. Both are adjusted for splits and dividends, but as of
    different days, so the old part is rescaled per stock by the ratio of the two over the days they share.
    A stock with no shared days keeps only its current prices."""
    cols = ["date", "ticker", "open", "high", "low", "close", "volume"]
    px = px[cols]
    start = px["date"].min()
    both = base[base["date"] >= start].merge(px[["date", "ticker", "close"]], on=["date", "ticker"], suffixes=("", "_now"))
    k = (both["close_now"] / both["close"]).groupby(both["ticker"]).median()
    old = base[(base["date"] < start) & base["ticker"].isin(k.index)][cols].copy()
    r = old["ticker"].map(k).astype(float)
    for c in ("open", "high", "low", "close"):
        old[c] = old[c] * r
    old["volume"] = old["volume"] / r
    out = pd.concat([old, px], ignore_index=True)
    del old, both
    out["ticker"] = pd.Categorical(out["ticker"].astype(str), categories=sorted(px["ticker"].astype(str).unique()))
    return out.drop_duplicates(["date", "ticker"], keep="last")


def load() -> dict:
    """Everything the signals need. Raises if an input is missing: a score built without one is a
    different model from the one that was tested."""
    for f in (HISTORY, DATA_DIR / "events.parquet", DATA_DIR / "prices.parquet", DATA_DIR / "fundamentals.parquet", DATA_DIR / "sec_tickers.parquet"):
        if not f.exists():
            raise FileNotFoundError(f"{f} is missing: the long-history model cannot run without it")
    from .sessions import add_pending_session
    px = pd.read_parquet(DATA_DIR / "prices.parquet", columns=["date", "ticker", "open", "high", "low", "close", "volume"])
    px["date"] = pd.to_datetime(px["date"]).astype("datetime64[ns]")
    px = add_pending_session(px)
    base = pd.read_parquet(HISTORY)
    base["date"] = pd.to_datetime(base["date"]).astype("datetime64[ns]")
    ev = pd.read_parquet(DATA_DIR / "events.parquet", columns=["ticker", "form", "items", "session", "date"])
    return dict(px=splice(base, px), events=ev[ev["form"] == "8-K"],
                fundamentals=pd.read_parquet(DATA_DIR / "fundamentals.parquet"),
                sectors=pd.read_parquet(DATA_DIR / "sec_tickers.parquet", columns=["ticker", "sic", "sector"]))


# ---------------------------------------------------------------------------------------------- signals
class Market:
    """Wide tables (day by stock) shared by the signals and the targets."""

    def __init__(self, d: dict):
        px = d["px"]
        days, i = np.unique(px["date"].values, return_inverse=True)
        cat = px["ticker"].astype("category").cat
        tk, j = pd.Index(cat.categories.astype(str), name="ticker"), cat.codes.values

        def wide(k):
            a = np.full((len(days), len(tk)), np.nan)
            a[i, j] = px[k].values
            return pd.DataFrame(a, index=pd.DatetimeIndex(days, name="date"), columns=tk)
        o, self.h, c, v = wide("open"), wide("high"), wide("close"), wide("volume")
        self.o, self.c = o.where(o > 0), c.where(c > 0)
        c, o = self.c, self.o
        self.dates, self.tk = c.index, c.columns
        self.lr = np.log(c / c.shift(1)).clip(-1, 1)
        self.oc = np.log(c / o).clip(-1, 1)
        self.on = self.lr - self.oc
        self.dv = v * c
        self.adv = self.dv.rolling(20, min_periods=15).mean().shift(1)
        self.age = c.notna().cumsum().shift(1)
        self.liq = (self.adv.rank(axis=1, ascending=False) <= TOP) & (c.shift(1) >= 5) & (self.age >= 60) & (self.adv >= 5e6)
        sec = d["sectors"].drop_duplicates("ticker").set_index("ticker").reindex(self.tk)
        self.industry = sec["sic"].astype(str).str[:2].where(sec["sic"].notna(), "NA").values
        self.sector = sec["sector"].fillna("NA").values
        self.sig = self.lr.ewm(span=20, min_periods=15).std().shift(1).clip(lower=0.004)
        self.mk = self.lr.where(self.liq).mean(axis=1)
        b = (self.lr.rolling(120, min_periods=50).cov(self.mk).div(self.mk.rolling(120, min_periods=50).var(), axis=0)).shift(1)
        self.beta = b.clip(-0.5, 3.5) * 0.7 + 0.3


def signals(m: Market, d: dict):
    """Yield (name, day-by-stock table). Everything is shifted so day t holds only what was known before its open."""
    lr, oc, on, sig, dates, tk = m.lr, m.oc, m.on, m.sig, m.dates, m.tk
    last = lambda x: x.shift(1)
    roll = lambda x, n, k=None: x.rolling(n, min_periods=k or int(n * .7))
    by_ind = lambda x: x.T.groupby(m.industry).transform("mean").T
    res = lr.sub(m.beta.mul(m.mk, axis=0))
    ires = res - by_ind(res)
    yield "rev1", -last(res) / sig
    yield "rev5", -last(roll(lr, 5).sum()) / sig
    yield "rev5_res", -last(roll(res, 5).sum()) / sig
    rev5_ind = -last(roll(ires, 5).sum()) / sig
    yield "rev5_ind", rev5_ind
    yield "rev21", -last(roll(lr, 21).sum())
    yield "rev21_ind", -last(roll(ires, 21).sum()) / sig
    yield "mom12_1", roll(lr, 231, 180).sum().shift(22)
    yield "mom6_1", roll(lr, 105, 80).sum().shift(22)
    yield "resmom12_1", (roll(res, 231, 180).sum() / roll(res, 231, 180).std()).shift(22)
    yield "resmom6_1", (roll(res, 105, 80).sum() / roll(res, 105, 80).std()).shift(22)
    yield "mom12_7", roll(lr, 126, 100).sum().shift(127)
    yield "indmom1", last(by_ind(roll(lr, 21).sum()))
    yield "indmom6", last(by_ind(roll(lr, 126).sum()))
    yield "indrev1d", last(by_ind(lr))
    yield "hi52", last(m.c / roll(m.h, 252, 200).max())
    yield "lowvol", -last(roll(lr, 252, 120).std())
    yield "lowivol", -last(roll(res, 60).std())
    yield "lowbeta", -m.beta
    yield "lowmax", -last(roll(lr, 21).max())
    for n in (5, 20, 60):
        yield f"intra{n}", last(roll(oc, n).mean()) / sig
        yield f"over{n}", last(roll(on, n).mean()) / sig
    yield "tow60", (last(roll(oc, 60).mean()) - last(roll(on, 60).mean())) / sig
    yield "gap1", last(on) / sig
    yield "intra1", last(oc) / sig
    yield "hvp", last(np.log(m.dv / m.dv.rolling(50, min_periods=30).mean()))
    yield "hvp5", last(np.log(roll(m.dv, 5).mean() / roll(m.dv, 60).mean()))
    yield "amihud", last(np.log((lr.abs() / m.dv.replace(0, np.nan)).rolling(60, min_periods=40).mean() + 1e-15))
    w21 = roll(lr.sub(m.mk, axis=0), 21).sum()                # the same 21 sessions, one to five years ago
    past = [w21.shift(252 * k - 20) for k in range(1, 6)]
    yield "season_m", sum(p.fillna(0) for p in past) / sum(p.notna() for p in past).replace(0, np.nan)
    del w21, past
    rel = oc.sub(oc.where(m.liq).mean(axis=1), axis=0)
    yield "season_oc", sum(rel.shift(5 * k).fillna(0) for k in range(1, 21)) / sig
    yield "skew", -last(roll(lr, 60).skew())
    yield "trend200", last(m.c / roll(m.c, 200, 150).mean())

    wide = lambda a: pd.DataFrame(a, index=dates, columns=tk)
    ev = d["events"][d["events"]["ticker"].isin(tk)]
    at = lambda e: (dates.searchsorted(e["date"]), tk.get_indexer(e["ticker"]))
    rep = np.zeros((len(dates), len(tk)), bool)
    i, j = at(ev[ev["items"].str.contains("2.02", regex=False, na=False)])
    ok = i < len(dates)
    rep[i[ok], j[ok]] = True                                  # the first session that could react to results
    ear = last((res.where(rep) / sig).ffill(limit=60))
    yield "ear", ear
    n = wide(np.repeat(np.arange(len(dates), dtype=float)[:, None], len(tk), axis=1))
    since = last(n - n.where(rep).ffill())
    yield "ear20", ear.where(since < 20, 0.0).where(ear.notna())
    yield "rev5_noearn", rev5_ind.where(~(since < 6), 0.0)
    yield "earn_soon", ((since >= 56) & (since <= 66)).astype(float).where(since.notna())
    k8 = np.zeros((len(dates), len(tk)))
    i, j = at(ev[ev["session"] != "open"])
    ok = i < len(dates)
    np.add.at(k8, (i[ok], j[ok]), 1)
    yield "k8_20", -last(roll(wide(k8), 20, 1).sum())
    del rep, k8, n, since, ear, rev5_ind

    fu = d["fundamentals"]
    fu = fu[fu["ticker"].isin(tk)].sort_values("report_date")

    def filed(k):                                             # usable from the session after the filing
        q = fu[["ticker", "report_date", k]].dropna()
        a = np.full((len(dates), len(tk)), np.nan)
        i = dates.searchsorted(q["report_date"]) + 1
        ok = i < len(dates)
        a[i[ok], tk.get_indexer(q["ticker"])[ok]] = q[k].values[ok]
        return wide(a).ffill(limit=300)
    for k in ("gross_margin", "operating_margin", "net_margin", "fcf_margin", "revenue_growth_yoy", "eps_growth_yoy"):
        yield f"f_{k}", filed(k)
    sh = filed("shares")
    ni = np.log(sh / sh.shift(252))
    yield "noissue", -ni.where(ni.abs() < 1.0)


def place(x: np.ndarray, liq: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Each value's place among that day's most traded stocks, -0.5 to 0.5. Stocks outside that group are
    put on the same scale by where their value would fall."""
    out = (pd.DataFrame(np.where(liq, x, np.nan)).rank(axis=1, pct=True).values - 0.5).astype(np.float32)
    for i in np.flatnonzero((want & ~liq).any(axis=1)):
        ref = np.sort(x[i, liq[i] & np.isfinite(x[i])])
        j = np.flatnonzero(want[i] & ~liq[i] & np.isfinite(x[i]))
        if len(ref) and len(j):
            out[i, j] = np.searchsorted(ref, x[i, j]) / len(ref) - 0.5
    return out


class Table:
    """The signals of every row that is trained on or scored, as one array."""

    def __init__(self, d: dict, scan_only: bool = False):
        m = self.m = Market(d)
        self.liq = m.liq.values
        year = m.dates.year.values
        rows = np.zeros(len(m.dates), bool)
        rows[-1] = True
        test = rows if scan_only else (year >= TEST_FROM)
        self.want = (m.age.values >= 60) & m.c.shift(1).notna().values & test[:, None]
        if not scan_only:
            self.want |= self.liq & (year >= TRAIN_FROM)[:, None]
        self.i, self.j = np.nonzero(self.want)
        self.X = np.empty((len(self.i), len(FEATURES)), np.float32)
        seen = []
        lo = int(self.i.min())                                # skip ranking days that are never used
        for name, w in signals(m, d):
            v = w.values[lo:].astype(np.float64)
            del w
            v[~np.isfinite(v)] = np.nan
            self.X[:, FEATURES.index(name)] = place(v, self.liq[lo:], self.want[lo:])[self.i - lo, self.j]
            seen.append(name)
        assert sorted(seen) == sorted(FEATURES), "signal list and labels differ"
        self.inliq = self.liq[self.i, self.j]

    def target(self, h: int) -> np.ndarray:
        """Return from the open over h sessions with sector, market sensitivity, volatility and size removed
        by a weighted regression each day, in units of the stock's own normal move."""
        m = self.m
        f = np.expm1(np.log(m.c.shift(-(h - 1)) / m.o)).values
        beta, sig, size = m.beta.values, m.sig.values, np.log(m.adv.values)
        dummies = pd.get_dummies(pd.Series(m.sector)).values.astype(float)
        out = np.full(f.shape, np.nan, np.float32)
        z = lambda q: (q - q.mean()) / (q.std() + 1e-12)
        for i in range(int(self.i.min()), len(f)):
            k = self.liq[i] & np.isfinite(f[i]) & np.isfinite(beta[i]) & np.isfinite(sig[i])
            if k.sum() < 100:
                continue
            y = f[i, k]
            y = np.clip(y, *np.quantile(y, [.005, .995]))
            s, w = sig[i, k], 1 / sig[i, k]
            g = dummies[k]
            A = np.column_stack([g[:, g.sum(0) > 0], z(beta[i, k]), z(np.log(s)), z(size[i, k])])
            coef = np.linalg.lstsq(A * w[:, None], y * w, rcond=None)[0]
            out[i, k] = (y - A @ coef) / (s * np.sqrt(h))
        return out


# ------------------------------------------------------------------------------------------------ model
def fit(t: Table, y: np.ndarray, h: int, end: int) -> dict:
    """Ridge and trees on days before `end`, leaving out the last h + 5 so no label reaches past it. What is
    learned is each stock's place in that day's returns, not the return itself: on raw returns a few wild
    moves steer the fit, and the one-day score on 2024 to 2026 fell from 0.015 to 0.011."""
    step = 2 if h <= 5 else 5                                 # neighbouring days share most of their label
    first = int(np.searchsorted(t.m.dates.year.values, TRAIN_FROM))
    days = np.zeros(len(t.m.dates), bool)
    days[np.arange(first, max(first, end - h - 5), step)] = True
    r = days[t.i] & t.inliq
    r[r] = np.isfinite(y[t.i[r], t.j[r]])
    X, i = t.X[r], t.i[r]
    Y = pd.Series(y[i, t.j[r]])
    Y = (Y.groupby(i).rank(pct=True) - 0.5).values.astype(np.float32)
    ridge = Ridge(alpha=len(Y) * .02).fit(np.nan_to_num(X), Y)
    trees = [lgb.LGBMRegressor(objective="regression", n_estimators=300, learning_rate=.03, num_leaves=15, min_child_samples=2000,
                               subsample=.5, subsample_freq=1, colsample_bytree=.5, reg_lambda=20., verbose=-1, random_state=s).fit(X, Y)
             for s in range(SEEDS)]
    return dict(ridge=ridge, trees=trees, rows=int(len(Y)))


def predict(t: Table, models: dict, r: np.ndarray) -> pd.DataFrame:
    """Scores for the chosen rows: for each hold the average place of the two models, then `day` and `swing`,
    each with mean 0 and spread 1 over that day's most traded stocks."""
    i, j, liq = t.i[r], t.j[r], t.inliq[r]
    u, d = np.unique(i, return_inverse=True)

    def spread(p):
        w = np.full((len(u), len(t.m.tk)), np.nan)
        w[d, j] = p
        l = np.zeros(w.shape, bool)
        l[d, j] = liq
        return place(w, l, np.isfinite(w))[d, j].astype(float)

    X = t.X[r]
    blend = {h: spread(k["ridge"].predict(np.nan_to_num(X))) + spread(np.mean([g.predict(X) for g in k["trees"]], axis=0))
             for h, k in models.items()}
    out = pd.DataFrame({"day": blend[1], "swing": sum(blend.values())})
    for c in out:
        g = out[c].where(liq).groupby(d)
        out[c] = ((out[c] - g.transform("mean")) / g.transform("std")).astype(np.float32)
    out.index = pd.MultiIndex.from_arrays([t.m.dates[i], t.m.tk[j]], names=["date", "ticker"])
    out["ranked"] = liq
    return out


def grade(t: Table, s: pd.DataFrame, y: dict, holds=(1, 5, 10, 21), k: int = 25, cost: float = 1e-3) -> list[dict]:
    """How the out-of-sample scores did at each hold: what the Performance page shows."""
    m, liq = t.m, t.liq
    wide = {c: s[c].unstack().reindex(index=m.dates, columns=m.tk).values for c in ("day", "swing")}
    rows = []
    for h in holds:
        col = "day" if h == 1 else "swing"
        p = np.where(liq, wide[col], np.nan)
        f = np.where(liq, (m.c.shift(-(h - 1)) / m.o - 1).values, np.nan)
        x = f - np.nanmean(f, axis=1, keepdims=True)
        rec = []
        for i in np.flatnonzero(m.dates.year >= TEST_FROM):
            ok = np.isfinite(p[i]) & np.isfinite(y[h][i]) & np.isfinite(x[i])
            if ok.sum() < 100:
                continue
            q, e = p[i, ok], x[i, ok]
            a, b = pd.Series(q).rank(), pd.Series(y[h][i, ok]).rank()
            o = np.argsort(q)
            rec.append((m.dates[i], a.corr(b), (e[o[-k:]] > 0).mean(), (e[o[:k]] > 0).mean(), (e > 0).mean(), e[o[-k:]].mean(), e[o[:k]].mean()))
        r = pd.DataFrame(rec, columns=["date", "ic", "top_beat", "bottom_beat", "any_beat", "top", "bottom"]).set_index("date")
        block = r["ic"].groupby(np.arange(len(r)) // h).mean()
        rows.append(dict(days=h, score=col, ic=float(r["ic"].mean()), t=float(block.mean() / block.std() * np.sqrt(len(block))),
                         top_beat=float(r["top_beat"].mean()), bottom_beat=float(r["bottom_beat"].mean()), any_beat=float(r["any_beat"].mean()),
                         top_excess=float(r["top"].mean()), bottom_excess=float(r["bottom"].mean()), cost=cost,
                         top_excess_net=float(r["top"].mean() - cost), start=str(r.index[0].date()), end=str(r.index[-1].date()),
                         years=[dict(year=int(a), ic=float(g["ic"].mean()), top_excess=float(g["top"].mean())) for a, g in r.groupby(r.index.year)]))
    return rows


def why(t: Table, models: dict, r: np.ndarray, top: int = 4) -> list[str]:
    """The signals that moved each stock's one-day score most (the trees' own accounting), as JSON."""
    X = t.X[r]
    c = np.mean([g.predict(X, pred_contrib=True)[:, :-1] for g in models[1]["trees"]], axis=0)
    out = []
    for i in range(len(X)):
        best, tot = np.argsort(-np.abs(c[i]))[:top], np.abs(c[i]).sum() + 1e-12
        out.append(json.dumps([dict(label=LABELS[FEATURES[b]], key=FEATURES[b], push=float(c[i, b]), share=float(abs(c[i, b]) / tot),
                                    value=None if np.isnan(X[i, b]) else round(float(X[i, b]) + 0.5, 3)) for b in best if abs(c[i, b]) > 0]))
    return out


def score_last(t: Table, models: dict) -> pd.DataFrame:
    r = t.i == len(t.m.dates) - 1
    s = predict(t, models, r)
    s["why"] = why(t, models, r)
    s.to_parquet(DIR / "live.parquet")
    return s


def full(log=print) -> dict:
    DIR.mkdir(parents=True, exist_ok=True)
    d = load()
    t = Table(d)
    del d
    dates, year = t.m.dates, t.m.dates.year.values
    log(f"long-history model: {dates[0].date()} to {dates[-1].date()}, {len(t.X):,} rows, {len(FEATURES)} signals")
    y = {h: t.target(h) for h in HOLDS}
    parts = []
    for yr in range(TEST_FROM, int(year[-1]) + 1):            # each year is scored by models that never saw it
        models = {h: fit(t, y[h], h, int(np.searchsorted(year, yr))) for h in HOLDS}
        parts.append(predict(t, models, year[t.i] == yr))
        log(f"  {yr} scored by models trained on {models[1]['rows']:,} rows up to {yr - 1}")
    oos = pd.concat(parts).sort_index()
    oos.to_parquet(DIR / "oos.parquet")
    rep = dict(version=VERSION, trained_through=str(dates[-1].date()), signals=len(FEATURES), holds=grade(t, oos, y))
    models = {h: fit(t, y[h], h, len(dates)) for h in HOLDS}
    joblib.dump(dict(version=VERSION, features=FEATURES, models=models), DIR / "models.joblib")
    score_last(t, models)
    gain = np.mean([g.booster_.feature_importance("gain") for k in models.values() for g in k["trees"]], axis=0)
    rep["importances"] = [dict(feature=LABELS[FEATURES[i]], importance=float(gain[i] / gain.sum())) for i in np.argsort(-gain)[:20]]
    (DIR / "report.json").write_text(json.dumps(rep))
    scores.cache_clear()
    for r in rep["holds"]:
        log(f"  {r['days']:>2}-day: rank score {r['ic']:.4f} (t {r['t']:.1f}); top 25 beat the average stock {r['top_beat']:.1%} "
            f"against {r['any_beat']:.1%} for any stock; {r['top_excess_net'] * 100:+.2f}% a hold after costs")
    return rep


def scan(log=print) -> bool:
    """Score the next session. The evening run already did it if nothing has closed since."""
    from .sessions import next_session
    last = pd.read_parquet(DATA_DIR / "prices.parquet", columns=["date"])["date"].max()
    nxt, f = next_session(last), DIR / "live.parquet"
    if f.exists() and f.stat().st_mtime > (DIR / "models.joblib").stat().st_mtime - 60:
        if pd.read_parquet(f, columns=["day"]).index.get_level_values("date").max() == nxt:
            log(f"long-history model: {nxt.date()} is already scored")
            return True
    saved = joblib.load(DIR / "models.joblib")
    if saved["version"] != VERSION or saved["features"] != FEATURES:
        raise RuntimeError("the stored models are from another version: run `python -m stockgpt.horizon full`")
    s = score_last(Table(load(), scan_only=True), saved["models"])
    scores.cache_clear()
    log(f"long-history model: {len(s):,} stocks scored for {s.index[0][0].date()}")
    return True


# ------------------------------------------------------------------------------------- use by the app
def report() -> dict | None:
    f = DIR / "report.json"
    return json.loads(f.read_text()) if f.exists() else None


@lru_cache(maxsize=1)
def scores() -> pd.DataFrame | None:
    """Every stored score: out-of-sample history, plus the live sessions scored since."""
    f, live = DIR / "oos.parquet", DIR / "live.parquet"
    if not f.exists():
        return None
    s = pd.read_parquet(f, columns=["day", "swing"])
    if live.exists():
        n = pd.read_parquet(live, columns=["day", "swing"])
        s = pd.concat([s[~s.index.isin(n.index)], n])
    return s


def active() -> bool:
    return (DIR / "oos.parquet").exists()


def lookup(index: pd.MultiIndex) -> pd.DataFrame | None:
    """`mu` and `mu5` for these rows in the app's units, or None if no day here has been scored. On a scored
    day a stock without a score (too new) gets 0, meaning no view."""
    s = scores()
    if s is None:
        return None
    out = s.reindex(index)
    day = out["day"].notna().groupby(index.get_level_values("date")).transform("any").values
    if not day.any():
        return None
    return pd.DataFrame({"mu": np.where(day, out["day"].fillna(0) * DAY_SCALE, np.nan),
                         "mu5": np.where(day, out["swing"].fillna(0) * SWING_SCALE, np.nan)}, index=index)


def reasons_for(index: pd.MultiIndex) -> list[list[dict]] | None:
    f = DIR / "live.parquet"
    if not f.exists():
        return None
    w = pd.read_parquet(f, columns=["why"])["why"].reindex(index)
    return None if w.isna().all() else [json.loads(x) if isinstance(x, str) else [] for x in w]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["full", "scan"])
    a = ap.parse_args()
    full() if a.mode == "full" or not (DIR / "models.joblib").exists() else scan()
